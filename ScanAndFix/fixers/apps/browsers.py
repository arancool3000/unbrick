#!/usr/bin/env python3
"""Unbrick apps fixer: browser repairs for Chrome, Edge, Brave, Chromium, Firefox and Safari.

    python3 browsers.py scan [--json] [--managed yes|no|auto] [--home DIR ...]
    python3 browsers.py fix  --run-dir DIR [--force] [--managed yes|no|auto] [--home DIR ...]

What counts as a problem (detected first, fixed only if present, checked again after):
  * a search engine, home page or start-up page that points at a known hijacker site or carries a
    hijacker's tracking code, set in the profile or by an extension that takes over those settings
  * policy files doing the same on a computer that nobody manages (no company, school or MDM); the
    operating-system script handles the Windows registry and Mac configuration profiles, this file
    handles policy *files*
  * a damaged settings file (the browser won't start, or keeps throwing its settings away)
Only pointed out, never changed, because people, schools, parental controls and companies set these on
purpose: a site this file doesn't know, extensions or a proxy set by a policy, Firefox's own proxy.
What is also a common trick of adware (an unknown search engine, forced extensions on a Mac or PC nobody
manages) is a WARNING, so it is never reported as "nothing wrong".

The fix keeps bookmarks, saved passwords, history and cookies where they are:
  1. the profile (without caches) is copied to the stick first;
  2. only the settings files are MOVED into the run folder (Quarantine/apps/<run>/files/N/...);
  3. each move is written to <run>/restore.log, so the OS script's "undo" puts everything back.
A browser that is open is never touched: it is reported and skipped.

Exit codes: 0 nothing wrong, 1 problems found and all fixed, 2 something still needs the person,
3 the check could not run. Every line printed is plain English; there are never tracebacks.
Python 3.6+ standard library only. Windows, Mac and Linux.
"""
import os, re, sys, json, time, shutil, socket, struct, zipfile, platform, subprocess

SYSTEM = platform.system()          # Windows | Darwin | Linux
MiB = 1024 * 1024
STAMP = time.strftime("%H:%M:%S")

# ------------------------------------------------------------------ output

COUNTS = {"found": 0, "fixed": 0, "left": 0}
JSON_OUT = []
QUIET = False


def say(line):
    if not QUIET:
        try:
            print(line, flush=True)
        except Exception:
            pass


def found(what):
    COUNTS["found"] += 1
    JSON_OUT.append({"level": "found", "text": what})
    say("  FOUND browsers: " + what)


def fixed(what):
    COUNTS["fixed"] += 1
    JSON_OUT.append({"level": "fixed", "text": what})
    say("  %s FIXED browsers: %s" % (time.strftime("%H:%M:%S"), what))


def warn(what):
    COUNTS["left"] += 1
    JSON_OUT.append({"level": "warning", "text": what})
    say("  WARNING: browsers: " + what)


def ok(what):
    JSON_OUT.append({"level": "ok", "text": what})
    say("  OK browsers: " + what)


def skipped(what):
    JSON_OUT.append({"level": "skipped", "text": what})
    say("  SKIPPED browsers: " + what)


# ------------------------------------------------------------------ site rules

_KNOWN_SEARCH = re.compile(
    r"(^|\.)("
    r"google\.[a-z.]{2,8}|bing\.com|duckduckgo\.com|yahoo\.com|yahoo\.co\.jp|ecosia\.org|startpage\.com|"
    r"brave\.com|qwant\.com|yandex\.[a-z.]{2,8}|ya\.ru|baidu\.com|naver\.com|seznam\.cz|kagi\.com|daum\.net|"
    r"sogou\.com|so\.com|mail\.ru|perplexity\.ai|you\.com|mojeek\.com|wikipedia\.org|amazon\.[a-z.]{2,8}|"
    r"ebay\.[a-z.]{2,8}|msn\.com|microsoft\.com|apple\.com|mozilla\.org|firefox\.com|chatgpt\.com|swisscows\.ch|"
    r"metager\.org|searx\.[a-z.]+|search\.yahoo\.com"
    r")$")
_HIJACK_QUERY = re.compile(r"(hspart=|[?&]fr=yhs|/yhs/|[?&]ptag=|[?&]affid=|searchsid=|[?&]trackid=sp-|"
                           r"[?&]chnl=|[?&]sxt=|[?&]sp_ids=)", re.I)
# antivirus programs send searches through Yahoo with a partner code too: that is not a hijack
_PARTNER = re.compile(r"[?&]hspart=(mozilla|avast|avg|symantec|norton|mcafee|trendmicro|avira|bitdefender)\b", re.I)
_SEARCHY_HOST = re.compile(r"((?<!re)search|srch|query|qry|find|seek|results|lookup|navigat)", re.I)
# names of well-known search hijackers: only these (or a tracking code) are proof enough to reset a profile
_HIJACKER = re.compile(r"searchmine|search-?baron|searchmarquis|mysearchdial|mysearch\d|yessearch|websearches|nationzoom|qvo6|"
                       r"delta-search|delta-homes|babylon\.com|conduit\.com|snap\.do|chromesearch|weknow\.ac|sweet-page|omiga-plus|"
                       r"istartsurf|trovi\.com|trovigo|mystartsearch|(?:^|\.)v9\.com|awesomehp|hohosearch|oursurfing|safefinder|searchpulse", re.I)
SURE = re.compile(r"known hijacker|tracking code")
_LOCAL_HOST = re.compile(r"^(localhost|127\.\d+\.\d+\.\d+|\[?::1\]?|0\.0\.0\.0)$", re.I)
_BLANK = ("", "about:blank", "about:home", "about:newtab", "chrome://newtab/", "chrome://newtab",
          "edge://newtab/", "edge://newtab", "about:welcome", "chrome://welcome/", "favorites://", "topsites://")


def _s(v):
    """Settings files can hold anything (numbers, lists, null): treat every value as text."""
    return v if isinstance(v, str) else ("" if v is None else str(v))


def host_of(url):
    url = _s(url).strip()
    if url.startswith("{google:baseURL}"):
        return "www.google.com"
    m = re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://(?:[^@/]*@)?(\[[^\]]+\]|[^/:?#]+)", url)
    if m:
        return m.group(1).lower().rstrip(".")
    m = re.match(r"^([a-z0-9.-]+\.[a-z]{2,})(?:[/:?#]|$)", url, re.I)   # "www.example.com/..." without scheme
    return m.group(1).lower() if m else ""


def _own_network(h):
    """A site on this computer or the home, school or work network."""
    if _LOCAL_HOST.match(h) or "." not in h or h.endswith((".local", ".lan", ".home", ".internal", ".intranet", ".corp")):
        return True
    return bool(re.match(r"^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)[\d.]+$", h))


def is_known_search(url):
    return bool(_KNOWN_SEARCH.search(host_of(url)))


def search_problem(url):
    """Why a *search* URL is a hijack, or None."""
    url = _s(url)
    if not url:
        return None
    h = host_of(url)
    if url.startswith("{google:baseURL}") or url.startswith("{bing:baseURL}"):
        return None
    if not h:
        return None
    if _HIJACKER.search(h):
        return "a known hijacker (%s)" % h
    if _HIJACK_QUERY.search(url) and not (_PARTNER.search(url) and _KNOWN_SEARCH.search(h)):
        return "%s with a hijacker's tracking code" % h
    if _KNOWN_SEARCH.search(h) or _own_network(h):
        return None
    return "a site Unbrick doesn't know (%s)" % h


def page_problem(url):
    """Why a *home or start-up page* is a hijack, or None. Ordinary sites the person chose are fine."""
    u = _s(url).strip()
    if u.lower() in _BLANK or u.startswith(("chrome://", "edge://", "about:", "brave://", "file:", "chrome-extension://", "moz-extension://")):
        return None
    h = host_of(u)
    if not h:
        return None
    if _HIJACKER.search(h):
        return "a known hijacker (%s)" % h
    if _HIJACK_QUERY.search(u) and not (_PARTNER.search(u) and _KNOWN_SEARCH.search(h)):
        return "%s with a hijacker's tracking code" % h
    if _KNOWN_SEARCH.search(h) or _own_network(h):
        return None
    if _SEARCHY_HOST.search(h):
        return "a search-redirect site (%s)" % h
    return None


def proxy_alive(host, port, timeout=2.0):
    try:
        s = socket.create_connection((host, int(port)), timeout=timeout)
        s.close()
        return True
    except Exception:
        return False


# ------------------------------------------------------------------ small helpers

def run(cmd, timeout=20):
    kw = {}
    if SYSTEM == "Windows":
        kw["creationflags"] = 0x08000000
    try:
        p = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=timeout, **kw)
        return p.returncode, p.stdout.decode("utf-8", "replace")
    except Exception:
        return None, ""


def read_json(path):
    """(data, state): state is ok | missing | damaged | unreadable."""
    try:
        with open(path, "rb") as f:
            raw = f.read(64 * MiB)
    except FileNotFoundError:
        return None, "missing"
    except Exception:
        return None, "unreadable"
    try:
        text = raw.decode("utf-8-sig")
        if "\x00" in text:
            return None, "damaged"
        data = json.loads(text)
        if not isinstance(data, dict):
            return None, "damaged"
        return data, "ok"
    except Exception:
        return None, "damaged"


def dig(d, *keys):
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def safe_label(s):
    """Text shown to the person: any printable character, but no tabs or line breaks."""
    return re.sub(r"[\x00-\x1f\x7f]", "_", str(s))[:80]


def safe_name(s):
    return re.sub(r"[^A-Za-z0-9 ._()-]", "_", str(s))[:60]


def free_bytes(path):
    try:
        return shutil.disk_usage(path).free
    except Exception:
        return 0


# ------------------------------------------------------------------ mozlz4 (Firefox's compressed JSON)

def lz4_block_decompress(src, size):
    dst = bytearray()
    i, n = 0, len(src)
    while i < n:
        token = src[i]; i += 1
        lit = token >> 4
        if lit == 15:
            while True:
                b = src[i]; i += 1; lit += b
                if b != 255:
                    break
        dst += src[i:i + lit]; i += lit
        if i >= n:
            break
        off = src[i] | (src[i + 1] << 8); i += 2
        if off == 0 or off > len(dst):
            raise ValueError("bad offset")
        ml = token & 15
        if ml == 15:
            while True:
                b = src[i]; i += 1; ml += b
                if b != 255:
                    break
        ml += 4
        start = len(dst) - off
        for k in range(ml):
            dst.append(dst[start + k])
        if len(dst) > size:
            raise ValueError("too long")
    return bytes(dst)


def read_mozlz4(path):
    """(data, state) like read_json."""
    try:
        with open(path, "rb") as f:
            raw = f.read(64 * MiB)
    except FileNotFoundError:
        return None, "missing"
    except Exception:
        return None, "unreadable"
    try:
        if raw[:8] != b"mozLz40\0":
            return None, "damaged"
        size = struct.unpack("<I", raw[8:12])[0]
        data = json.loads(lz4_block_decompress(raw[12:], size).decode("utf-8"))
        return (data, "ok") if isinstance(data, dict) else (None, "damaged")
    except Exception:
        return None, "damaged"


def write_mozlz4(path, obj):
    """Literal-only LZ4 block (valid, uncompressed). Used by the tests to make real sample files."""
    body = json.dumps(obj).encode("utf-8")
    n = len(body)
    out = bytearray()
    if n >= 15:
        out.append(0xF0)
        rest = n - 15
        while rest >= 255:
            out.append(255); rest -= 255
        out.append(rest)
    else:
        out.append(n << 4)
    out += body
    with open(path, "wb") as f:
        f.write(b"mozLz40\0" + struct.pack("<I", n) + bytes(out))


# ------------------------------------------------------------------ restore log (shared with the OS scripts)

class Run:
    """The run folder on the stick: files/ for moved items, backup/ for profile copies, restore.log."""

    def __init__(self, run_dir):
        self.dir = run_dir
        self.log = os.path.join(run_dir, "restore.log")
        self.n = 0
        self.homes = home_tokens()
        os.makedirs(os.path.join(run_dir, "files"), exist_ok=True)

    def tok(self, path):
        """Replace a home folder (which carries the person's name) with ~uid=N / ~sid=S-1-..."""
        p = os.path.abspath(path)
        for home, token in self.homes:
            if p == home or p.startswith(home + os.sep):
                return token + p[len(home):].replace("\\", "/")
        return p.replace("\\", "/") if SYSTEM == "Windows" else p

    def record(self, *fields):
        for f in fields:
            if "\t" in f or "\n" in f or "\r" in f:
                raise OSError("odd name")
        with open(self.log, "a", encoding="utf-8") as f:
            f.write("\t".join(fields) + "\n")

    def slot(self):
        """Next unused files/N folder (the OS scripts write into the same run folder)."""
        self.n += 1
        while os.path.exists(os.path.join(self.dir, "files", str(self.n))):
            self.n += 1
        return self.n

    def move(self, path):
        """Move a file/folder into the quarantine and log it. Returns True on success.

        The stick is another disk, so a move is really copy + remove. The copy goes to "<name>.part" and is only
        renamed to its logged name once it is complete; undo ignores .part, so a full stick or a kill half way
        never puts half a folder back over the person's intact original. The original is removed only after a
        complete copy exists. Folder contents' permissions are written to .unbrick-modes, because the stick
        (exFAT) doesn't keep them and undo must put them back exactly."""
        if any(c in path for c in "\t\r\n"):
            return False
        self.slot()
        rel = "files/%d/%s" % (self.n, safe_name(os.path.basename(path)) or "item")
        dst = os.path.join(self.dir, rel)
        part = dst + ".part"
        try:
            st = os.lstat(path)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            owner = "%d:%d" % (getattr(st, "st_uid", 0), getattr(st, "st_gid", 0))
            mode = "%o" % (st.st_mode & 0o7777)
            is_dir = os.path.isdir(path) and not os.path.islink(path)
            if is_dir and SYSTEM != "Windows":
                write_modes(path, os.path.join(os.path.dirname(dst), ".unbrick-modes"))
            # log first: if the move is cut short, undo still knows where the item went
            self.record("MOVED", self.tok(path), rel, owner, mode)
        except Exception:
            return False
        try:
            os.rename(path, dst)          # same disk: instant and all-or-nothing
            return True
        except OSError:
            pass
        try:
            if is_dir:
                shutil.copytree(path, part, symlinks=True, copy_function=_copy_quiet)
            elif os.path.islink(path):
                os.symlink(os.readlink(path), part)
            else:
                _copy_quiet(path, part)
            os.rename(part, dst)
        except Exception:
            # incomplete copy (stick full, read-only, cut short): the original is untouched; drop our half copy
            try:
                shutil.rmtree(part) if os.path.isdir(part) and not os.path.islink(part) else os.remove(part)
            except Exception:
                pass
            return False
        try:
            shutil.rmtree(path) if is_dir else os.remove(path)
        except Exception:
            # the complete copy is on the stick; undo puts it back and keeps whatever is left here beside it
            return not os.path.lexists(path)
        return True


def _copy_quiet(src, dst, *, follow_symlinks=True):
    """copy2, but a stick that can't keep permissions or times is not an error (the data is what matters)."""
    shutil.copyfile(src, dst, follow_symlinks=follow_symlinks)
    try:
        shutil.copystat(src, dst, follow_symlinks=follow_symlinks)
    except Exception:
        pass
    return dst


def write_modes(top, out):
    """Permissions and owners of everything inside a folder: "relative path<TAB>mode<TAB>uid:gid" per line."""
    lines = []
    for root, dirs, files in os.walk(top):
        for n in dirs + files:
            p = os.path.join(root, n)
            r = os.path.relpath(p, top)
            if any(c in r for c in "\t\r\n"):
                continue
            try:
                st = os.lstat(p)
            except Exception:
                continue
            if os.path.islink(p):
                continue
            lines.append("%s\t%o\t%d:%d" % (r.replace(os.sep, "/"), st.st_mode & 0o7777, st.st_uid, st.st_gid))
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + ("\n" if lines else ""))


def home_tokens():
    out = []
    if SYSTEM == "Windows":
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList")
            i = 0
            while True:
                try:
                    sid = winreg.EnumKey(k, i)
                except OSError:
                    break
                i += 1
                try:
                    sk = winreg.OpenKey(k, sid)
                    p = os.path.expandvars(winreg.QueryValueEx(sk, "ProfileImagePath")[0])
                    if sid.startswith("S-1-5-21-") or sid.startswith("S-1-12-"):
                        out.append((os.path.abspath(p), "~sid=" + sid))
                except OSError:
                    pass
        except Exception:
            pass
    else:
        try:
            import pwd
            for pw in pwd.getpwall():
                d = pw.pw_dir or ""
                if d.startswith(("/home/", "/Users/")) and len(d.split("/")) >= 3:
                    out.append((os.path.abspath(d), "~uid=%d" % pw.pw_uid))
        except Exception:
            pass
    out.sort(key=lambda t: -len(t[0]))
    return out


# ------------------------------------------------------------------ where things live

def user_homes(extra):
    if extra:
        return [h for h in extra if os.path.isdir(h)]
    homes = []
    if SYSTEM == "Windows":
        for home, _ in home_tokens():
            if os.path.isdir(home):
                homes.append(home)
    else:
        base = "/Users" if SYSTEM == "Darwin" else "/home"
        try:
            for n in sorted(os.listdir(base)):
                p = os.path.join(base, n)
                if os.path.isdir(p) and not n.startswith(".") and n not in ("Shared", "Guest"):
                    homes.append(p)
        except Exception:
            pass
        if SYSTEM == "Linux" and os.path.isdir("/root") and os.access("/root", os.R_OK):
            homes.append("/root")
    if not homes:
        homes = [os.environ.get("UNBRICK_HOME") or os.path.expanduser("~")]
    return homes


CHROMIUM = [  # (name, process names, {os: [user-data dirs relative to home]})
    ("Chrome", ("chrome", "chrome.exe", "Google Chrome"), {
        "Windows": ["AppData/Local/Google/Chrome/User Data"],
        "Darwin": ["Library/Application Support/Google/Chrome"],
        "Linux": [".config/google-chrome", ".var/app/com.google.Chrome/config/google-chrome"]}),
    ("Edge", ("msedge", "msedge.exe", "Microsoft Edge"), {
        "Windows": ["AppData/Local/Microsoft/Edge/User Data"],
        "Darwin": ["Library/Application Support/Microsoft Edge"],
        "Linux": [".config/microsoft-edge"]}),
    ("Brave", ("brave", "brave.exe", "Brave Browser"), {
        "Windows": ["AppData/Local/BraveSoftware/Brave-Browser/User Data"],
        "Darwin": ["Library/Application Support/BraveSoftware/Brave-Browser"],
        "Linux": [".config/BraveSoftware/Brave-Browser"]}),
    ("Chromium", ("chromium", "chromium-browser", "chromium.exe", "Chromium"), {
        "Windows": ["AppData/Local/Chromium/User Data"],
        "Darwin": ["Library/Application Support/Chromium"],
        "Linux": [".config/chromium", "snap/chromium/common/chromium"]}),
]
FIREFOX_DIRS = {"Windows": ["AppData/Roaming/Mozilla/Firefox"],
                "Darwin": ["Library/Application Support/Firefox"],
                "Linux": [".mozilla/firefox", "snap/firefox/common/.mozilla/firefox",
                          ".var/app/org.mozilla.firefox/.mozilla/firefox"]}

CHROMIUM_POLICY_DIRS = {"Linux": ["/etc/opt/chrome/policies", "/etc/chromium/policies", "/etc/chromium-browser/policies",
                                  "/etc/opt/edge/policies", "/etc/brave/policies"]}
FIREFOX_POLICY_FILES = {
    "Linux": ["/etc/firefox/policies/policies.json", "/usr/lib/firefox/distribution/policies.json",
              "/usr/lib64/firefox/distribution/policies.json", "/usr/lib/firefox-esr/distribution/policies.json",
              "/opt/firefox/distribution/policies.json"],
    "Darwin": ["/Applications/Firefox.app/Contents/Resources/distribution/policies.json"],
    "Windows": [os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Mozilla Firefox", "distribution", "policies.json"),
                os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Mozilla Firefox", "distribution", "policies.json")],
}

CACHE_DIRS = {"Cache", "Code Cache", "GPUCache", "DawnCache", "DawnGraphiteCache", "DawnWebGPUCache", "GrShaderCache",
              "ShaderCache", "CacheStorage", "ScriptCache", "Application Cache", "Media Cache", "cache2", "startupCache",
              "thumbnails", "jumpListCache", "OfflineCache", "crashes", "minidumps", "Crashpad", "optimization_guide_model_store",
              "Safe Browsing", "component_crx_cache", "segmentation_platform"}
SKIP_FILES = {"SingletonLock", "SingletonSocket", "SingletonCookie", "lock", "parent.lock", ".parentlock", "LOCK", "lockfile"}
ESSENTIAL = {"Bookmarks", "Bookmarks.bak", "Login Data", "Login Data For Account", "History", "Web Data", "Preferences",
             "Secure Preferences", "Favicons", "Cookies", "Top Sites", "Shortcuts",
             "places.sqlite", "favicons.sqlite", "logins.json", "logins-backup.json", "key4.db", "cert9.db", "cookies.sqlite",
             "prefs.js", "user.js", "search.json.mozlz4", "formhistory.sqlite", "handlers.json", "extensions.json"}


def running_processes():
    names = set()
    if SYSTEM == "Windows":
        rc, out = run(["tasklist", "/FO", "CSV", "/NH"])
        for line in out.splitlines():
            m = re.match(r'^"([^"]+)"', line)
            if m:
                names.add(m.group(1).lower())
    else:
        rc, out = run(["ps", "-A", "-o", "comm="])
        for line in out.splitlines():
            line = line.strip()
            if line:
                names.add(line.lower())
                names.add(os.path.basename(line).lower())
    return names or None          # None: the list could not be read, so nobody may assume a browser is closed


def is_running(procs, needles):
    if procs is None:
        return True
    for n in needles:
        n = n.lower()
        if n in procs or (n + ".exe") in procs or (len(n) > 15 and n[:15] in procs):   # Linux cuts names at 15 letters
            return True
    return False


# ------------------------------------------------------------------ Chromium checks

def _msg(ext_dir, manifest, value):
    """Resolve __MSG_name__ placeholders from the extension's default locale."""
    if not isinstance(value, str) or "__MSG_" not in value:
        return value
    loc = manifest.get("default_locale") or "en"
    for l in (loc, "en", "en_US"):
        data, st = read_json(os.path.join(ext_dir, "_locales", l, "messages.json"))
        if st == "ok":
            def rep(m):
                e = data.get(m.group(1)) or data.get(m.group(1).lower()) or {}
                return e.get("message", "") if isinstance(e, dict) else ""
            return re.sub(r"__MSG_([A-Za-z0-9_@]+)__", rep, value)
    return value


def _ext_off(sources, ext_id):
    """Has the person switched this extension off? Then it changes nothing. (Not listed: assume it is on.)"""
    for p in sources:
        e = dig(p, "extensions", "settings", ext_id)
        if isinstance(e, dict):
            return e.get("state") == 0 or bool(e.get("disable_reasons"))
    return False


def chromium_extension_hijacks(profile, sources=()):
    """[(extension name, reason)] for extensions that take over search, home page or start-up pages."""
    out = []
    base = os.path.join(profile, "Extensions")
    try:
        ids = os.listdir(base)
    except Exception:
        return out
    for ext_id in ids:
        if _ext_off(sources, ext_id):
            continue
        d = os.path.join(base, ext_id)
        try:
            versions = sorted(os.listdir(d))
        except Exception:
            continue
        for v in versions[-1:]:
            ed = os.path.join(d, v)
            man, st = read_json(os.path.join(ed, "manifest.json"))
            if st != "ok":
                continue
            o = man.get("chrome_settings_overrides")
            if not isinstance(o, dict):
                continue
            name = safe_name(_msg(ed, man, man.get("name", ext_id)))
            sp = o.get("search_provider")
            if isinstance(sp, dict):
                why = search_problem(_msg(ed, man, sp.get("search_url", "")))
                if why:
                    out.append((name, "it changes the search engine to " + why))
            why = page_problem(_msg(ed, man, o.get("homepage", "")))
            if why:
                out.append((name, "it changes the home page to " + why))
            for u in o.get("startup_pages") or []:
                why = page_problem(_msg(ed, man, u))
                if why:
                    out.append((name, "it opens " + why + " at start-up"))
                    break
    return out


def sure(why):
    """hijack: proven, may be reset. note: the person, a school or a company may have chosen it, so only point it out.
    tell: the same, but an unknown search engine is so often a hijacker that the person should look at it."""
    return "hijack" if SURE.search(why) else "tell" if "a site Unbrick doesn't know" in why else "note"


def check_chromium_profile(browser, profile):
    """List of (reason, kind). kind: hijack | damaged | unreadable | note | tell (needs the person)."""
    issues = []
    label = os.path.basename(profile)
    prefs, st = read_json(os.path.join(profile, "Preferences"))
    sprefs, sst = read_json(os.path.join(profile, "Secure Preferences"))
    if st == "damaged":
        issues.append(("its settings file is damaged (the browser may crash or keep resetting)", "damaged"))
    if sst == "damaged":
        issues.append(("its protected settings file is damaged", "damaged"))
    if st == "unreadable":
        return [("its settings can't be read (permission)", "unreadable")]
    # Windows and Mac keep the settings hijackers like best in the protected file, Linux in the ordinary one: look in both
    seen = set()
    def add(what, why, tail=""):
        if why and (what, why) not in seen:
            seen.add((what, why))
            issues.append((what + why + tail, sure(why)))
    sources = [p for p in (sprefs, prefs) if p]
    for p in sources:
        add("search engine changed to ", search_problem(dig(p, "default_search_provider_data", "template_url_data", "url") or
                                                        dig(p, "default_search_provider", "search_url")))
        if not p.get("homepage_is_newtabpage", True) or p.get("homepage"):
            add("home page changed to ", page_problem(p.get("homepage", "")))
        if dig(p, "session", "restore_on_startup") == 4:
            for u in dig(p, "session", "startup_urls") or []:
                why = page_problem(u)
                if why:
                    add("opens ", why, " at start-up")
                    break
    for name, why in chromium_extension_hijacks(profile, sources):
        issues.append(("extension \"%s\": %s" % (name, why), sure(why)))
    return issues


def chromium_profiles(user_data):
    out = []
    try:
        for n in sorted(os.listdir(user_data)):
            p = os.path.join(user_data, n)
            if (n == "Default" or n.startswith("Profile ")) and os.path.isdir(p):
                out.append(p)
    except Exception:
        pass
    return out


# ------------------------------------------------------------------ Firefox checks

_PREF = re.compile(r'^\s*user_pref\(\s*"((?:[^"\\]|\\.)+)"\s*,\s*(.+?)\s*\)\s*;\s*(?://.*|/\*.*\*/\s*)?$')


def parse_prefs(path):
    """(dict, state, bad_lines)."""
    try:
        with open(path, "rb") as f:
            raw = f.read(32 * MiB)
    except FileNotFoundError:
        return {}, "missing", 0
    except Exception:
        return {}, "unreadable", 0
    if b"\x00" in raw:
        return {}, "damaged", 1
    prefs, bad = {}, 0
    # people's own user.js files (and ready-made ones) have long comments; those are not damage
    for line in re.sub(r"(?ms)^\s*/\*.*?\*/", "", raw.decode("utf-8", "replace")).splitlines():
        s = line.strip()
        if not s or s.startswith(("//", "#", "/*", "*")):
            continue
        m = _PREF.match(s)
        if not m:
            bad += 1
            continue
        v = m.group(2)
        try:
            val = json.loads(v)
        except Exception:
            val = v.strip('"')
        prefs[m.group(1)] = val
    return prefs, ("damaged" if bad > 3 else "ok"), bad


def firefox_profiles(fxdir):
    out = []
    ini = os.path.join(fxdir, "profiles.ini")
    try:
        with open(ini, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except Exception:
        return out
    for sect in re.split(r"(?m)^\[", text):
        if not sect.startswith("Profile"):
            continue
        kv = dict(re.findall(r"(?m)^(\w+)=(.*)$", sect))
        p = kv.get("Path", "").strip()
        if not p:
            continue
        full = os.path.join(fxdir, p) if kv.get("IsRelative", "1").strip() == "1" else p
        full = os.path.normpath(full)
        # profiles.ini can point anywhere; only a folder that really is a Firefox profile is ever reset
        # (never "/", a home folder or the Firefox folder itself)
        if full in ("/", os.path.normpath(fxdir), os.path.dirname(os.path.normpath(fxdir))) or \
                os.path.isdir(os.path.join(full, "Desktop")) or len(full.rstrip("\\/")) <= 3 or \
                not any(os.path.exists(os.path.join(full, n)) for n in ("prefs.js", "times.json", "places.sqlite", "compatibility.ini")):
            continue
        if os.path.isdir(full) and full not in out:
            out.append(full)
    return out


def firefox_extension_hijacks(profile, off=()):
    out = []
    d = os.path.join(profile, "extensions")
    try:
        names = os.listdir(d)
    except Exception:
        return out
    for n in names:
        if (n[:-4] if n.endswith(".xpi") else n) in off:
            continue
        p = os.path.join(d, n)
        man = None
        try:
            if n.endswith(".xpi") and os.path.isfile(p):
                with zipfile.ZipFile(p) as z:
                    man = json.loads(z.read("manifest.json").decode("utf-8-sig"))
            elif os.path.isdir(p):
                man, st = read_json(os.path.join(p, "manifest.json"))
        except Exception:
            man = None
        if not isinstance(man, dict):
            continue
        o = man.get("chrome_settings_overrides")
        if not isinstance(o, dict):
            continue
        nm = man.get("name", n)
        nm = safe_name(n if "__MSG_" in str(nm) else nm)
        sp = o.get("search_provider")
        if isinstance(sp, dict):
            why = search_problem(sp.get("search_url", ""))
            if why:
                out.append((nm, "it changes the search engine to " + why))
        why = page_problem(o.get("homepage", ""))
        if why:
            out.append((nm, "it changes the home page to " + why))
    return out


def check_firefox_profile(profile, managed):
    issues = []
    prefs, st, bad = parse_prefs(os.path.join(profile, "prefs.js"))
    user, ust, ubad = parse_prefs(os.path.join(profile, "user.js"))
    if st == "damaged":
        issues.append(("its settings file (prefs.js) is damaged", "damaged"))
    if ust == "damaged":
        issues.append(("its user.js file is damaged", "damaged"))
    merged = dict(prefs)
    merged.update(user)
    hijack_keys = ("browser.startup.homepage", "browser.search.", "keyword.URL", "network.proxy.", "browser.newtab.url")
    if user and any(k.startswith(hijack_keys) for k in user) and not managed:
        bad_ones = [k for k in user if k.startswith(hijack_keys)]
        for k in bad_ones:
            v = str(user[k])
            if ("homepage" in k and SURE.search(page_problem(v.split("|")[0]) or "")) or \
                    ("keyword.URL" in k and SURE.search(search_problem(v) or "")):
                issues.append(("a user.js file forces its settings back at every start (%s)" % k, "hijack"))
                break
    for u in str(merged.get("browser.startup.homepage", "")).split("|"):
        why = page_problem(u)
        if why:
            issues.append(("home page changed to " + why, sure(why)))
            break
    why = search_problem(str(merged.get("keyword.URL", "")))
    if why:
        issues.append(("address-bar search changed to " + why, sure(why)))
    # proxy inside Firefox
    ptype = merged.get("network.proxy.type")
    if ptype == 1:
        h, p = merged.get("network.proxy.http") or merged.get("network.proxy.ssl"), \
            merged.get("network.proxy.http_port") or merged.get("network.proxy.ssl_port") or 0
        if h and p and not proxy_alive(str(h), p):
            issues.append(("its own proxy (%s:%s) doesn't answer, so pages won't load. If it belongs to work, school or a VPN, "
                           "connect to that first; if not, choose No proxy in Firefox > Settings > Network Settings" % (safe_name(h), p), "tell"))
    elif ptype == 2 and not managed:
        pac = str(merged.get("network.proxy.autoconfig_url", ""))
        hh = host_of(pac)
        if pac and not _LOCAL_HOST.match(hh or "x") and not pac.startswith("file:"):
            issues.append(("its traffic is sent through a proxy script from %s" % (hh or "an unknown place"), "note"))
    # search engine
    sj = os.path.join(profile, "search.json.mozlz4")
    data, sst = read_mozlz4(sj)
    if sst == "damaged":
        issues.append(("its search-engine list is damaged", "damaged"))
    elif data:
        md = data.get("metaData") or {}
        cur_id, cur_name = md.get("defaultEngineId"), md.get("current")
        for e in data.get("engines") or []:
            if not isinstance(e, dict):
                continue
            if (cur_id and e.get("id") == cur_id) or (cur_name and e.get("_name") == cur_name):
                if e.get("_isAppProvided") or str(e.get("_loadPath", "")).startswith("[app]"):
                    break
                tmpl = ""
                for u in e.get("_urls") or []:
                    if isinstance(u, dict) and (u.get("type") in (None, "text/html")):
                        tmpl = u.get("template", "")
                        break
                why = search_problem(tmpl)
                if why:
                    issues.append(("search engine changed to " + why, sure(why)))
                break
    ext, est = read_json(os.path.join(profile, "extensions.json"))
    if est == "damaged":
        issues.append(("its add-on list is damaged", "damaged"))
    off = {_s(a.get("id")) for a in ((ext or {}).get("addons") or []) if isinstance(a, dict) and a.get("active") is False}
    for name, why in firefox_extension_hijacks(profile, off):
        issues.append(("add-on \"%s\": %s" % (name, why), sure(why)))
    return issues


# ------------------------------------------------------------------ Safari (Mac)

def safari_plist(home):
    for rel in ("Library/Containers/com.apple.Safari/Data/Library/Preferences/com.apple.Safari.plist",
                "Library/Preferences/com.apple.Safari.plist"):
        p = os.path.join(home, rel)
        if os.path.exists(p):
            return p
    return None


def check_safari(home):
    import plistlib
    p = safari_plist(home)
    if not p:
        return None, []
    try:
        with open(p, "rb") as f:
            d = plistlib.load(f)
    except PermissionError:
        return p, [("its settings need Full Disk Access to check (System Settings > Privacy & Security)", "unreadable")]
    except Exception:
        return p, [("its settings file is damaged", "damaged")]
    issues = []
    why = page_problem(d.get("HomePage", ""))
    if why:
        issues.append(("home page changed to " + why, sure(why)))
    return p, issues


def fix_safari(run_, home, plist):
    """Back up Safari's settings with `defaults export`, then remove the hijacked home page as that user."""
    try:
        st = os.stat(home)
    except Exception:
        return False
    uid = st.st_uid
    domain = plist[:-len(".plist")]
    run_.slot()
    rel = "files/%d/safari-settings.plist" % run_.n
    dst = os.path.join(run_.dir, rel)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    as_user = ["sudo", "-u", "#%d" % uid] if os.geteuid() == 0 and uid != 0 else []
    rc, out = run(as_user + ["defaults", "export", domain, "-"], timeout=20)
    if rc != 0 or not out.strip():
        return False
    with open(dst, "w", encoding="utf-8") as f:
        f.write(out)
    run_.record("DEFAULTS", str(uid), run_.tok(domain), rel)
    rc, _ = run(as_user + ["defaults", "delete", domain, "HomePage"], timeout=20)
    return rc == 0


# ------------------------------------------------------------------ policy files

KNOWN_GOOD_EXT = set()   # nothing is assumed good on a computer nobody manages


def chromium_policy_issues(pol):
    issues = []
    if not isinstance(pol, dict):
        return issues
    fl = pol.get("ExtensionInstallForcelist")
    if isinstance(fl, dict):
        fl = list(fl.values())
    if isinstance(fl, list) and fl:
        ids = [str(x).split(";")[0][:32] for x in fl]
        issues.append("forces %d extension(s) that can't be removed (%s)" % (len(ids), ", ".join(ids[:3])))
    es = pol.get("ExtensionSettings")
    if isinstance(es, dict):
        forced = [k for k, v in es.items() if isinstance(v, dict) and v.get("installation_mode") in ("force_installed", "normal_installed") and k != "*"]
        if forced:
            issues.append("forces %d extension(s) through extension settings" % len(forced))
    for key, what, fn in (("HomepageLocation", "home page", page_problem), ("NewTabPageLocation", "new-tab page", page_problem),
                          ("DefaultSearchProviderSearchURL", "search engine", search_problem)):
        v = pol.get(key)
        if isinstance(v, str):
            why = fn(v)
            if why:
                issues.append("locks the %s to %s" % (what, why))
    for u in pol.get("RestoreOnStartupURLs") or []:
        why = page_problem(str(u))
        if why:
            issues.append("locks the start-up page to " + why)
            break
    if pol.get("ProxyServer") or pol.get("ProxyPacUrl") or (isinstance(pol.get("ProxySettings"), dict) and
                                                           pol["ProxySettings"].get("ProxyMode") in ("fixed_servers", "pac_script")) \
            or pol.get("ProxyMode") in ("fixed_servers", "pac_script"):
        issues.append("forces all browsing through a proxy")
    return issues


def firefox_policy_issues(doc):
    pol = doc.get("policies") if isinstance(doc, dict) else None
    issues = []
    if not isinstance(pol, dict):
        return issues
    ex = pol.get("Extensions")
    if isinstance(ex, dict) and (ex.get("Install") or ex.get("Locked")):
        issues.append("forces add-ons that can't be removed")
    es = pol.get("ExtensionSettings")
    if isinstance(es, dict) and any(isinstance(v, dict) and v.get("installation_mode") in ("force_installed", "normal_installed")
                                    for k, v in es.items() if k != "*"):
        issues.append("forces add-ons through extension settings")
    hp = pol.get("Homepage")
    if isinstance(hp, dict):
        why = page_problem(str(hp.get("URL", "")))
        if why:
            issues.append("locks the home page to " + why)
    se = pol.get("SearchEngines")
    if isinstance(se, dict):
        for e in se.get("Add") or []:
            if isinstance(e, dict) and e.get("Name") == se.get("Default"):
                why = search_problem(str(e.get("URLTemplate", "")))
                if why:
                    issues.append("locks the search engine to " + why)
    px = pol.get("Proxy")
    if isinstance(px, dict) and px.get("Mode") in ("manual", "autoConfig"):
        issues.append("forces all browsing through a proxy")
    return issues


def package_owned(path):
    """Linux: a file shipped by the distribution's own package is not a hijack."""
    if SYSTEM != "Linux":
        return False
    for cmd in (["dpkg", "-S", path], ["rpm", "-qf", path], ["pacman", "-Qo", path]):
        if shutil.which(cmd[0]):
            rc, out = run(cmd, timeout=15)
            if rc == 0 and out.strip() and "not owned" not in out:
                return True
    return False


def policy_files():
    """[(browser, path, kind)] kind: chromium-json | firefox-json | firefox-plist | managed-plist."""
    out = []
    for d in CHROMIUM_POLICY_DIRS.get(SYSTEM, []):
        for sub in ("managed", "recommended"):
            dd = os.path.join(d, sub)
            try:
                for n in sorted(os.listdir(dd)):
                    if n.endswith(".json"):
                        out.append(("Chromium-family", os.path.join(dd, n), "chromium-json"))
            except Exception:
                pass
    for p in FIREFOX_POLICY_FILES.get(SYSTEM, []):
        if os.path.isfile(p):
            out.append(("Firefox", p, "firefox-json"))
    if SYSTEM == "Darwin":
        p = "/Library/Preferences/org.mozilla.firefox.plist"
        if os.path.isfile(p):
            out.append(("Firefox", p, "firefox-plist"))
        mp = "/Library/Managed Preferences"
        try:
            for root, dirs, files in os.walk(mp):
                for n in files:
                    if n.startswith(("com.google.Chrome", "com.microsoft.Edge", "com.brave.Browser", "org.chromium.Chromium",
                                     "org.mozilla.firefox", "com.apple.Safari")) and n.endswith(".plist"):
                        out.append(("Managed", os.path.join(root, n), "managed-plist"))
        except Exception:
            pass
    return out


def check_policy_file(kind, path):
    import plistlib
    if kind == "chromium-json":
        d, st = read_json(path)
        return chromium_policy_issues(d) if st == "ok" else (["is damaged"] if st == "damaged" else [])
    if kind == "firefox-json":
        d, st = read_json(path)
        return firefox_policy_issues(d) if st == "ok" else (["is damaged"] if st == "damaged" else [])
    try:
        with open(path, "rb") as f:
            d = plistlib.load(f)
    except Exception:
        return []
    if kind == "firefox-plist":
        if not d.get("EnterprisePoliciesEnabled"):
            return []
        return firefox_policy_issues({"policies": d})
    if "firefox" in path:
        return firefox_policy_issues({"policies": d})
    if "Safari" in path:
        why = page_problem(str(d.get("HomePage", "")))
        return ["locks the home page to " + why] if why else []
    return chromium_policy_issues(d)


def detect_managed():
    if SYSTEM == "Linux":
        for p in ("/etc/sssd/sssd.conf", "/etc/krb5.keytab", "/var/lib/landscape/client"):
            if os.path.exists(p):
                return True
    return False


# ------------------------------------------------------------------ backup and reset

def tree_size(path, limit):
    total = 0
    for root, dirs, files in os.walk(path):
        dirs[:] = [d for d in dirs if d not in CACHE_DIRS]
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except Exception:
                pass
            if total > limit:
                return total
    return total


def backup_profile(run_, src, label):
    """Copy the profile without caches. Falls back to the irreplaceable files if it's huge. Returns rel path or None."""
    rel = "backup/%s" % safe_name(label)
    k = 1
    while os.path.exists(os.path.join(run_.dir, rel)):
        k += 1
        rel = "backup/%s-%d" % (safe_name(label), k)
    dst = os.path.join(run_.dir, rel)
    size = tree_size(src, 3 * 1024 * MiB)
    if size > 200 * MiB:
        say("  Saving a copy of %s to the stick first. This can take a few minutes..." % label.replace("-", " ", 1))
    essential_only = size > 2 * 1024 * MiB or free_bytes(run_.dir) < size + 500 * MiB
    errors = []

    def ignore(d, names):
        out = set()
        for n in names:
            full = os.path.join(d, n)
            if n in CACHE_DIRS or n in SKIP_FILES or os.path.islink(full):
                out.add(n)
            elif essential_only and os.path.isfile(full) and n not in ESSENTIAL and not n.endswith(("-journal", "-wal")):
                out.add(n)
            elif essential_only and os.path.isdir(full):
                out.add(n)
        return out

    def copy(s, d, *, follow_symlinks=True):
        try:
            return shutil.copy2(s, d)
        except Exception:
            try:
                return shutil.copyfile(s, d)
            except Exception:
                errors.append(s)

    if essential_only and free_bytes(run_.dir) < 300 * MiB:
        return None, "the stick is nearly full"
    try:
        shutil.copytree(src, dst, ignore=ignore, copy_function=copy)
    except shutil.Error:
        pass
    except Exception:
        return None, "the backup copy could not be made"
    crit = [e for e in errors if os.path.basename(e) in ("Bookmarks", "Login Data", "History", "places.sqlite", "logins.json", "key4.db")]
    if crit:
        return None, "some important files could not be copied"
    run_.record("BACKUP", run_.tok(src), rel)
    return rel, ("bookmarks, passwords, history and settings only (profile is large)" if essential_only else "")


CHROMIUM_RESET = ("Preferences", "Secure Preferences", "Extensions")
FIREFOX_RESET = ("prefs.js", "user.js", "search.json.mozlz4", "extensions.json", "extensions", "extension-settings.json",
                 "extension-preferences.json", "addonStartup.json.lz4", "extension-store")


def reset_profile(run_, profile, names):
    moved, failed = 0, 0
    for n in names:
        p = os.path.join(profile, n)
        if os.path.lexists(p):
            if run_.move(p):
                moved += 1
            else:
                failed += 1
    return moved, failed


# ------------------------------------------------------------------ main flow

def main(argv):
    global QUIET
    import argparse

    class P(argparse.ArgumentParser):
        def error(self, message):
            say("  SKIPPED browsers: the browser check was started with options it doesn't understand.")
            sys.exit(3)

    ap = P(add_help=True)
    ap.add_argument("action", choices=("scan", "fix"))
    ap.add_argument("--run-dir")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--force", action="store_true", help="reset every profile even if nothing looks wrong")
    ap.add_argument("--managed", default="auto", choices=("yes", "no", "auto"))
    ap.add_argument("--home", action="append", default=[])
    a = ap.parse_args(argv)
    QUIET = a.json
    managed = detect_managed() if a.managed == "auto" else a.managed == "yes"
    fix = a.action == "fix"
    run_ = None
    if fix:
        if not a.run_dir:
            say("  SKIPPED browsers: no place on the stick was given for backups, so nothing was changed.")
            return 3
        try:
            run_ = Run(a.run_dir)
        except Exception:
            say("  WARNING: browsers: the stick can't be written to, so nothing was changed (no place for backups).")
            return 2

    procs = running_processes()
    checked = 0
    # ---- profiles
    homes = user_homes(a.home)
    for hi, home in enumerate(homes):
        who = "user %d" % (hi + 1) if len(homes) > 1 else ""
        for name, pnames, dirs in CHROMIUM:
            for rel in dirs.get(SYSTEM, []):
                ud = os.path.join(home, rel)
                profs = chromium_profiles(ud)
                for prof in profs:
                    checked += 1
                    label = _label(name, safe_label(os.path.basename(prof)) if len(profs) > 1 else "", who)
                    try:
                        issues = check_chromium_profile(name, prof)
                        if a.force and not issues:
                            issues = [("reset asked for", "forced")]
                        _handle(run_, fix, procs, pnames, name, label, prof, issues, CHROMIUM_RESET,
                                "%s-%s" % (name, os.path.basename(prof)))
                    except Exception:
                        _odd(label, fix)
        for rel in FIREFOX_DIRS.get(SYSTEM, []):
            profs = firefox_profiles(os.path.join(home, rel))
            for prof in profs:
                checked += 1
                pname = os.path.basename(prof).split(".", 1)[-1]
                label = _label("Firefox", safe_name(pname) if len(profs) > 1 else "", who)
                try:
                    issues = check_firefox_profile(prof, managed)
                    if a.force and not issues:
                        issues = [("reset asked for", "forced")]
                    _handle(run_, fix, procs, ("firefox", "firefox.exe", "firefox-bin", "firefox-esr", "GeckoMain"), "Firefox", label, prof,
                            issues, FIREFOX_RESET, "Firefox-" + safe_name(pname))
                except Exception:
                    _odd(label, fix)
        if SYSTEM == "Darwin":
            plist, issues = check_safari(home)
            if plist:
                checked += 1
                for why, kind in issues:
                    if kind == "unreadable":
                        skipped("Safari: " + why)
                        continue
                    if kind == "note":
                        chosen("Safari: " + why)
                        continue
                    found("Safari: " + why)
                    if not fix:
                        continue
                    if is_running(procs, ("Safari",)):
                        warn("Safari is open, so its home page was not changed. Quit Safari and run this again.")
                    elif kind == "hijack" and fix_safari(run_, home, plist):
                        fixed("Safari: home page set back to Safari's default (old settings saved)")
                    else:
                        warn("Safari: open Safari > Settings > General and set the home page yourself.")
    # ---- policy files
    for browser, path, kind in policy_files():
        issues = check_policy_file(kind, path)
        if not issues:
            continue
        what = "%s policy file %s %s" % (browser, os.path.basename(path), "; ".join(issues))
        if managed:
            ok("%s (this computer is managed by an organisation, so it was left alone)" % what)
            continue
        if package_owned(path):
            ok("%s (shipped by the system's own package, left alone)" % what)
            continue
        if not any(SURE.search(i) for i in issues):
            if SYSTEM != "Linux" and any(i.startswith(("forces", "locks the search")) for i in issues):
                warn("something on this computer locks %s: it %s. Parental controls, antivirus programs, schools and work do this. If it "
                     "is none of those, run the virus scan%s." % (
                         "Chrome, Edge or Brave" if browser != "Firefox" and "firefox" not in path.lower() else "Firefox", "; and it ".join(issues),
                         ", and remove the profile you don't recognise in System Settings > General > Device Management" if kind == "managed-plist" else ""))
                continue
            COUNTS["asides"] = COUNTS.get("asides", 0) + 1
            ok("%s. Normal for work, school, parental controls or your own set-up, so it was left alone. If it is none of "
               "those, someone added it: %s" % (what, path))
            continue
        found(what)
        if not fix:
            continue
        if kind == "managed-plist":
            warn("%s comes from a configuration profile. Open System Settings > Privacy & Security > Profiles (or "
                 "General > Device Management) and remove the profile you don't recognise." % browser)
            continue
        if run_.move(path):
            if SYSTEM == "Darwin":
                run(["killall", "cfprefsd"])
            if not os.path.exists(path):
                fixed("%s policy file moved to Quarantine; the browser is no longer locked" % browser)
            else:
                warn("%s policy file came back straight away; something keeps re-creating it (run the virus scan)." % browser)
        else:
            warn("%s policy file could not be moved to the stick (is it full or read-only, or is Unbrick not running "
                 "as administrator?). Nothing was changed." % browser)
    if checked == 0:
        ok("no Chrome, Edge, Brave, Chromium, Firefox or Safari profiles on this computer")
    elif COUNTS["found"] == 0:
        ok("%d browser profile%s checked, nothing %swrong" % (checked, "" if checked == 1 else "s", "else " if COUNTS["left"] or COUNTS.get("asides") else ""))
    if a.json:
        print(json.dumps({"checked": checked, "counts": COUNTS, "items": JSON_OUT}))
    if COUNTS["found"] == 0:
        return 0
    return 2 if COUNTS["left"] else (1 if fix else 2)


def _label(name, profile, who):
    """Chrome; Chrome (profile "Work"); Chrome (profile "Work", user 2): no more than it takes to tell them apart."""
    bits = ", ".join(b for b in ("profile \"%s\"" % profile if profile else "", who) if b)
    return "%s (%s)" % (name, bits) if bits else name


def _odd(label, fix):
    """One profile had something unexpected in it: say so plainly and carry on with the others."""
    if fix:
        warn("%s could not be checked completely (its settings are in an unexpected form). Anything already moved "
             "is in the undo log; the other profiles were still checked." % label)
    else:
        skipped("%s could not be checked completely (its settings are in an unexpected form)" % label)


def chosen(what):
    COUNTS["asides"] = COUNTS.get("asides", 0) + 1
    ok("%s. %s" % (what, CHOSEN))


CHOSEN = "Fine if you, your school or your work chose it, so it was left alone. If not, change it in the browser's settings."


def _handle(run_, fix, procs, pnames, name, label, prof, issues, reset_names, backup_label):
    if not issues:
        return
    if any(k == "unreadable" for _, k in issues):
        skipped("%s: %s" % (label, issues[0][0]))
        return
    asides = [i for i in issues if i[1] in ("note", "tell")]
    issues = [i for i in issues if i[1] not in ("note", "tell")]
    for why, kind in asides:
        if kind == "tell" and not issues:     # a reset clears it anyway
            warn("%s: %s." % (label, why if "its own proxy" in why else why + ". If you didn't choose it, change it in %s's "
                              "settings, then run the virus scan" % name))
        elif kind == "note":
            chosen("%s: %s" % (label, why))
    if not issues:
        return
    if issues[0][1] != "forced":     # one line a browser: the first thing says enough
        more = len(issues) - 1
        found("%s: %s%s" % (label, issues[0][0], ", and %d more problem%s" % (more, "" if more == 1 else "s") if more else ""))
    if not fix:
        return
    if is_running(procs, pnames):
        warn("%s is open, so it was not reset. Close %s (all its windows) and run this again." % (label, name))
        return
    rel, note = backup_profile(run_, prof, backup_label)
    if not rel:
        warn("%s was not reset because %s. Nothing was changed." % (label, note))
        return
    if is_running(running_processes(), pnames):     # the copy can take minutes: it may have been opened meanwhile
        warn("%s was opened while its backup was being made, so it was not reset. Close %s and run this again." % (label, name))
        return
    moved, failed = reset_profile(run_, prof, reset_names)
    if failed:
        warn("%s: %d settings file(s) could not be moved; the rest were. Undo puts them all back." % (label, failed))
        return
    # verify: what's left in the profile must no longer show the problem
    if "Firefox" in label:
        left = [w for w, k in check_firefox_profile(prof, False) if k in ("hijack", "damaged")]
    else:
        left = [w for w, k in check_chromium_profile(name, prof) if k in ("hijack", "damaged")]
    if left:
        warn("%s was reset but still shows: %s. Run the virus scan; something may be putting it back." % (label, left[0]))
        return
    fixed("%s has fresh settings. Bookmarks, passwords and history are kept, and open tabs are under History. Extensions are off: "
          "add back the ones you want" % label)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")      # a profile name in another alphabet must not lose its line
    except Exception:
        pass
    try:
        rc = main(sys.argv[1:])
    except KeyboardInterrupt:
        say("  SKIPPED browsers: stopped.")
        rc = 3
    except Exception:
        say("  WARNING: browsers: the browser check stopped unexpectedly; nothing more was changed. "
            "Anything already moved is listed in the undo log.")
        rc = 3
    sys.exit(rc)
