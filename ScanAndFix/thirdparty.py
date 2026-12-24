#!/usr/bin/env python3
"""Unbrick Tool shop: free third-party repair tools for Windows, Mac and Linux (thirdparty*.json).

  python3 thirdparty.py list [words] [--os mac|windows|linux|all]   what each tool does, and whether it is on the stick
  python3 thirdparty.py show <id|words>                             the beginner steps for one tool
  python3 thirdparty.py fetch <id|words|all> [--os ...] [--to DIR]  download onto the stick (Tools/3rdparty/<id>)
  python3 thirdparty.py run <id|words>                              open it (open on a Mac, start on Windows)

Zips are unpacked; .dmg/.pkg/.exe are saved as they are (never mounted or installed). Tools marked manual have no free
direct link: the page to get them from is printed instead. Linux tools come from apt: their commands are printed."""
import errno, hashlib, io, json, os, platform, re, shutil, subprocess, sys, tarfile, time, urllib.error, urllib.parse, urllib.request, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
def _find_stick():
    """Same rule as gui.py: UNBRICK_STICK, else the folder holding ScanAndFix/ (directly or under 'System files')."""
    if os.environ.get("UNBRICK_STICK"): return os.environ["UNBRICK_STICK"]
    p = HERE
    for _ in range(8):
        if os.path.isdir(os.path.join(p, "ScanAndFix")): return p
        if os.path.isdir(os.path.join(p, "System files", "ScanAndFix")): return os.path.join(p, "System files")
        p = os.path.dirname(p)
    return os.path.dirname(HERE)
STICK = _find_stick()
# Booted from the stick's own rescue Linux (same test as gui.py): default to the Linux tools plus the Windows
# ones, which run from the Windows boot menu (T) of the same stick.
RESCUE = platform.system() == "Linux" and os.environ.get("UNBRICK_RESCUE") == "1"
UA = {"User-Agent": "Mozilla/5.0 Unbrick"}
CATALOGS = {"windows": "thirdparty.json", "mac": "thirdparty-mac.json", "linux": "thirdparty-linux.json"}
OS_ALIAS = {"mac": "mac", "macos": "mac", "darwin": "mac", "osx": "mac", "win": "windows", "windows": "windows",
            "linux": "linux", "pi": "linux", "all": "all"}


def this_os():
    s = platform.system()
    return "mac" if s == "Darwin" else "windows" if s == "Windows" else "linux"


def load(os_name="all"):
    out = []
    for o, f in CATALOGS.items():
        if os_name not in ("all", o): continue
        try:
            for t in json.load(open(os.path.join(HERE, f), encoding="utf-8"))["tools"]:
                out.append(dict(t, os=o))
        except (OSError, ValueError, KeyError):
            pass
    return out


def tool_dir(to, t):
    return os.path.join(to, t["id"])


def on_stick(to, t):
    if t.get("builtin"): return "built in"
    if t["os"] == "linux" and t.get("apt"): return "apt"
    d = tool_dir(to, t)
    if os.path.isdir(d) and any(not f.startswith(".") for _, _, fs in os.walk(d) for f in fs): return "on stick"
    return "manual" if t.get("manual") else "not yet"


def words(s):
    return re.findall(r"[a-z0-9]+", s.lower())


def find(query, tools):
    """Exact id, then name, then the best word match over name, category and description."""
    q = query.strip().lower()
    exact = sorted((t for t in tools if t["id"] == q), key=lambda t: t["os"] != this_os())   # same id on two OSes: this one first
    if exact: return exact[:1]
    hits = [t for t in tools if q and q in t["name"].lower()]
    if hits: return hits
    qw = set(words(q)) - {"i", "a", "the", "to", "my", "want", "it", "is", "of", "and", "on", "for", "mac", "windows", "linux"}
    scored = []
    for t in tools:
        bag = words(t["name"] + " " + t["id"]) * 3 + words(t.get("cat", "") + " " + t.get("what", ""))
        s = sum(bag.count(w) + sum(1 for b in bag if len(w) > 3 and b.startswith(w[:5])) * 0.5 for w in qw)
        if s: scored.append((s, t))
    scored.sort(key=lambda x: -x[0])
    return [t for s, t in scored if s >= scored[0][0] * 0.6][:6] if scored else []


TAG = {"on stick": "on the stick", "not yet": "not on the stick yet", "manual": "get it from its own website", "apt": "from your Linux's own software", "built in": "already on every Mac"}

def cmd_list(tools, to, query):
    if query: tools = find(query, tools)
    if not tools: print("No tool matches that. Try other words, such as battery, virus or partition."); return 1
    for o in ("windows", "mac", "linux"):
        mine = [t for t in tools if t["os"] == o]
        if not mine: continue
        print(f"\n=== {o.capitalize()} ({len(mine)} tool{'s' if len(mine) > 1 else ''}) ===")
        cats = {}
        for t in mine: cats.setdefault(t.get("cat", "Other"), []).append(t)
        for c in sorted(cats):
            if not query:   # everything at once: names only, or it's a wall of text
                print(f"  {c}: " + ", ".join(t["name"] + (" (on the stick)" if on_stick(to, t) == "on stick" else "") for t in cats[c])); continue
            print(f"\n  {c}")
            for t in cats[c]:
                tag = TAG[on_stick(to, t)] + (", for the Windows boot menu (T)" if o == "windows" and this_os() != "windows" and t.get("pe") else "")
                print(f"    {t['name']}  [{tag}]\n      {t.get('what', '')}")
    if query:
        i = tools[0]["id"]; st = on_stick(to, tools[0])
        more = f", 'fetch {i}' puts it on the stick" if st == "not yet" else f", 'run {i}' opens it" if st == "on stick" else ""
        print(f"\n{len(tools)} found. In a terminal: 'show {i}' gives the steps{more}.")
    else: print(f"\n{len(tools)} tools. Type a tool's name, or what you need (battery, virus, partition), to see what it does and get it.")
    return 0


def cmd_show(t, to):
    print(f"{t['name']}  ({t['os'].capitalize()}, {t.get('cat', '')})  [{TAG[on_stick(to, t)]}]\n\n{t.get('what', '')}\n")
    for i, h in enumerate(t.get("how", []), 1): print(f"  {i}. {h}")
    if t.get("needs"): print(f"\nNeeds: {t['needs']}")
    if "pe" in t: print("Works from the Windows boot menu (T)." if t["pe"] else "Run it inside Windows.")
    if t.get("apt"): print(f"Install: sudo apt install {t['apt']}")
    if t.get("page"): print(f"Page: {t['page']}")
    print(f"Folder on the stick: {tool_dir(to, t)}")
    return 0


def get(url):
    ua = {"User-Agent": "Unbrick/1.0"} if "sourceforge.net/" in url else UA   # SourceForge gives anything calling itself a browser a web page, not the file
    with urllib.request.urlopen(urllib.request.Request(url, headers=ua), timeout=60) as r:
        size = int(r.headers.get("Content-Length") or 0); got = []; n = 0; at = time.time() + 10
        for chunk in iter(lambda: r.read(1 << 20), b""):
            got.append(chunk); n += len(chunk)
            if time.time() > at: at = time.time() + 10; print(f"        {n >> 20}{f' of {size >> 20}' if size else ''} MB...", flush=True)
        if n < size: raise urllib.error.URLError("cut off")
        return b"".join(got), r.geturl()


def check(t, data):
    """A tool with a pinned fingerprint must match it: a changed file or an error page is never saved."""
    if t.get("sha256") and hashlib.sha256(data).hexdigest() != t["sha256"]: raise ValueError("the download isn't the file Unbrick expects, so it wasn't saved")
    if data[:200].lstrip().lower().startswith((b"<!doc", b"<html", b"<head")): raise ValueError("the website sent a web page instead of the file, so it wasn't saved")

def fetch_one(t, to):
    st = on_stick(to, t)
    if st in ("on stick", "built in"): print(f"  {t['name']} is already {'on every Mac' if st == 'built in' else 'on the stick'}."); return "ok"
    if st == "apt": print(f"  {t['name']} comes with your Linux's own software. In a terminal: sudo apt install {t['apt']}"); return "manual"
    if t.get("manual") or not (t.get("url") or t.get("github")):
        print(f"  {t['name']} can only be had from its maker's website: {t.get('page')}"); return "manual"
    print(f"  Getting {t['name']} from {'github.com' if t.get('github') else urllib.parse.urlparse(t['url']).netloc}...", flush=True)
    try:
        url = t.get("url")
        if t.get("github"):
            rel = json.loads(get(f"https://api.github.com/repos/{t['github']}/releases/latest")[0])
            url = next(x["browser_download_url"] for x in rel["assets"] if re.search(t["asset"], x["name"]))
        data, final = get(url); check(t, data)
        final_d = tool_dir(to, t); d = os.path.join(to, "." + t["id"] + ".part")   # only a finished tool counts as "on stick"
        shutil.rmtree(d, ignore_errors=True); os.makedirs(d)
        src = url if t.get("github") else final   # GitHub redirects to a signed, expiring URL: name and log the asset URL
        name = t.get("save") or urllib.parse.unquote(os.path.basename(urllib.parse.urlparse(src).path)) or t["id"]
        name = os.path.basename(name)
        if data[:2] == b"PK" and not name.lower().endswith((".exe", ".pkg", ".dmg")):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for m in z.namelist():   # refuse paths that climb out of the folder
                    if os.path.isabs(m) or ".." in m.replace("\\", "/").split("/"): raise ValueError(f"unsafe path in zip: {m}")
                if sys.platform == "darwin":   # ditto keeps .app bundles' executable bits and symlinks; zipfile drops them
                    p = os.path.join(d, ".download.zip"); open(p, "wb").write(data)
                    subprocess.run(["ditto", "-x", "-k", p, d], check=True); os.remove(p)
                else:
                    z.extractall(d)
        elif name.endswith((".tar.gz", ".tgz", ".tar.bz2", ".tar.xz")):
            with tarfile.open(fileobj=io.BytesIO(data)) as tf:
                tf.extractall(d, filter="data") if hasattr(tarfile, "data_filter") else tf.extractall(d)
        else:   # .dmg, .pkg, .exe, .iso: saved as is, never mounted or run
            open(os.path.join(d, name), "wb").write(data)
        shutil.rmtree(final_d, ignore_errors=True); os.replace(d, final_d); d = final_d   # it held no files, or on_stick would have said so
        with open(os.path.join(to, "fetched.txt"), "a") as f:
            f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')}  {t['id']}  {src}  sha256={hashlib.sha256(data).hexdigest()}\n")
        print(f"  {t['name']} is on the stick now ({max(1, len(data) >> 20)} MB), in {d}."); return "ok"
    except Exception as e:
        shutil.rmtree(os.path.join(to, "." + t["id"] + ".part"), ignore_errors=True)
        full = getattr(e, "errno", None) == errno.ENOSPC
        http = isinstance(e, urllib.error.HTTPError)
        why = ("the stick is full" if full else f"its website answered with an error ({e.code}). Try again later" if http
               else "couldn't reach the website. Check the internet connection and try again" if isinstance(e, (urllib.error.URLError, OSError)) and not isinstance(e, (PermissionError, FileNotFoundError))
               else "its maker has moved the download" if isinstance(e, StopIteration) else e if isinstance(e, ValueError) else "it couldn't be unpacked or saved on the stick")
        print(f"  Couldn't get {t['name']}: {why}." + (f" You can also get it from {t['page']}" if t.get("page") else "")); return "bad"


def find_run(t, to):
    if os.path.isabs(t["run"]) and os.path.exists(t["run"]): return t["run"]
    base = os.path.basename(t["run"].replace("\\", "/")).lower()
    d = tool_dir(to, t)
    for root, dirs, fs in os.walk(d):
        for n in dirs + fs:
            if n.lower() == base: return os.path.join(root, n)
    for root, dirs, fs in os.walk(d):   # fall back to any app, disk image, package or exe
        for n in dirs + fs:
            if n.lower().endswith((".app", ".dmg", ".pkg", ".exe")): return os.path.join(root, n)
    return None


def cmd_run(t, to):
    if t["os"] == "linux":
        cmd = t["run"]
        if shutil.which(cmd) and this_os() == "linux":
            print(f"Starting {cmd} (repair tools mostly need sudo: run 'sudo {cmd}' in a terminal if it says permission denied)")
            subprocess.Popen([cmd], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True); return 0   # it must outlive Unbrick
        print(f"{t['name']} isn't on this computer." + (f" In a Linux terminal:\n  sudo apt install {t['apt']}" if t.get("apt") else f" Get it from its maker's website: {t.get('page')}"))
        return 1
    p = find_run(t, to)
    if not p:
        print(f"{t['name']} isn't on the stick yet. " + (f"Get it from its maker's website: {t['page']}" if t.get("manual") and t.get("page") else f"Press Fetch first (in a terminal: thirdparty.py fetch {t['id']})."))
        return 1
    me = this_os()
    if me != t["os"]:
        if RESCUE and t["os"] == "windows": print(f"{t['name']} runs on Windows: restart, start from the stick and pick T in the Windows boot menu. It is at: {p}"); return 1
        print(f"{t['name']} is a {t['os'].capitalize()} tool; this computer runs {me}. It is at: {p}"); return 1
    print(f"Opening {p}")
    if t["os"] == "mac" and p.endswith(".dmg"): print("This is a disk image: macOS opens it, then drag the app into Applications.")
    if me == "mac": subprocess.Popen(["open", p])
    elif me == "windows": os.startfile(p)   # noqa: the 'start' equivalent
    return 0


def main(a):
    if not a or a[0] in ("-h", "--help", "help"): print(__doc__); return 0
    to = a[a.index("--to") + 1] if "--to" in a else os.path.join(STICK, "Tools", "3rdparty")
    os_name = OS_ALIAS.get(a[a.index("--os") + 1].lower(), "all") if "--os" in a else None
    rest = [x for i, x in enumerate(a[1:], 1) if x not in ("--to", "--os") and a[i - 1] not in ("--to", "--os")]
    cmd, query = a[0], " ".join(rest)
    default = "all" if cmd in ("show", "run") or (cmd == "list" and query) else this_os()
    tools = load(os_name or default)
    if RESCUE and not os_name and default == "linux": tools += load("windows")
    if cmd == "list": return cmd_list(tools, to, query)
    if not query: print(f"Say which tool, e.g. thirdparty.py {cmd} etrecheck"); return 2
    if cmd == "fetch" and query == "all":
        os.makedirs(to, exist_ok=True); r = [fetch_one(t, to) for t in tools]
        print(f"\n{r.count('ok')} tools are on the stick, {r.count('bad')} couldn't be downloaded, {r.count('manual')} are only on their maker's website.")
        return 1 if "bad" in r else 0
    hits = find(query, tools)
    if not hits: print(f"No tool matches '{query}'. Try 'list' to see them all."); return 1
    if len(hits) > 1 and hits[0]["id"] != query.lower():
        print(f"Best match for '{query}': {hits[0]['name']}  (also: {', '.join(h['id'] for h in hits[1:4])})\n")
    t = hits[0]
    if cmd == "show": return cmd_show(t, to)
    if cmd == "fetch": os.makedirs(to, exist_ok=True); return 0 if fetch_one(t, to) != "bad" else 1
    if cmd == "run": return cmd_run(t, to)
    print(__doc__); return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
