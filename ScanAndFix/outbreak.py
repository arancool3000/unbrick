#!/usr/bin/env python3
"""Unbrick outbreak fixes: known mass-bricking incidents (one bad update that broke many devices at once),
each with an exact, published fix recipe.

    outbreak.py scan                      read-only: does this computer (or attached phone) match a known outbreak?
    outbreak.py list                      every recipe the stick knows, with sources
    outbreak.py show <id>                 the recipe in plain English
    outbreak.py fix <id|matched> [--confirm FIX]   run the recipe (asks first; records how to undo it)
    outbreak.py undo [<id>]               reverse what fix did (no id: the most recent fix)
    outbreak.py update                    fetch new recipes from the Unbrick server (accepted only if signed)

Options: --root DIR   the Windows drive to work on from outside (boot menu / WinPE / a mounted disk).
           Paths in recipes are written as C:\\...; they are mapped onto DIR. Found automatically in WinPE.

Recipes are data, never code. A fix may only use these actions:
  rename_file (to .unbrick-disabled, never deleted), uninstall_kb, disable_service, revert_pending,
  set_registry (old value saved for undo) and guide (steps for a person). Anything else is refused.
"""
import os, sys, re, json, glob, time, base64, struct, shutil, fnmatch, platform, subprocess, urllib.request
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import ed25519verify  # noqa: E402

OS = platform.system()
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
HOME = os.path.join(STICK, "Reports") if os.access(STICK, os.W_OK) else os.path.expanduser("~/.unbrick")
BUILTIN = os.path.join(HERE, "outbreaks")
CACHE = os.path.join(HOME, "outbreaks-signed.json")     # the downloaded signed bundle, re-checked on every load
STATE = os.path.join(HOME, "outbreak-undo.json"); LAST = os.path.join(HOME, "outbreak-last.json")
LOG = os.path.join(HOME, "outbreak.log")

FORMAT = "unbrick-outbreaks/1"
# Public half of the outbreak-recipe signing key (backend/sign-outbreaks.py). Several allowed for rotation.
OUTBREAK_PUBLIC_KEYS = ["bbe39a852f7f46b1e94aa44e4598675170cf61d3489185b74c1584b10dc27ac7"]
DEFAULT_SERVER = "https://unbrick-community.arancool3000.workers.dev"

ACTIONS = {"rename_file", "uninstall_kb", "disable_service", "revert_pending", "set_registry", "guide"}
CHECKS = {"all", "any", "os", "file_glob", "kb_installed", "windows_build", "driver_present", "service_present",
          "bugcheck", "android", "linux_kernel", "path_exists", "router_model"}
SUFFIX = ".unbrick-disabled"

def say(s=""): print(s, flush=True)
def log(s):
    try:
        os.makedirs(HOME, exist_ok=True)
        with open(LOG, "a", errors="replace") as f: f.write(time.strftime("%F %T ") + s.rstrip() + "\n")
    except OSError: pass
class Nope(Exception): pass

def run(cmd, t=60):
    log("$ " + " ".join(cmd))
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace")
        return r.returncode, r.stdout + r.stderr
    except Exception as e: log(f"failed {e!r}"); return 1, str(e)

# ---------------------------------------------------------------- recipes: load + validate
def validate(r):
    """Return a list of problems; empty means the recipe only uses allowed checks and actions."""
    bad = []
    if not isinstance(r, dict): return ["not an object"]
    for k in ("id", "title", "date", "sources", "platforms", "detect", "fix"):
        if k not in r: bad.append(f"missing {k}")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,60}", str(r.get("id", ""))): bad.append("bad id")
    if not r.get("sources"): bad.append("no sources")
    def chk(c, depth=0):
        if depth > 6 or not isinstance(c, dict) or c.get("type") not in CHECKS: bad.append(f"unknown check {c!r:.60}"); return
        for sub in c.get("checks", []) if c["type"] in ("all", "any") else []: chk(sub, depth + 1)
    if "detect" in r: chk(r["detect"])
    for step in (r.get("fix") or []) + (r.get("undo") or []):
        if not isinstance(step, dict) or step.get("action") not in ACTIONS: bad.append(f"action not allowed: {step!r:.60}"); continue
        for key in ("path", "glob"):
            if ".." in str(step.get(key, "")): bad.append("'..' in a path")
        if step["action"] == "uninstall_kb" and not re.fullmatch(r"KB\d{6,8}", str(step.get("kb", ""))): bad.append("bad kb")
        if step["action"] == "disable_service" and not re.fullmatch(r"[\w.-]{1,80}", str(step.get("name", ""))): bad.append("bad service")
        if step["action"] == "set_registry" and str(step.get("hive", "")) not in ("SYSTEM", "SOFTWARE"): bad.append("bad hive")
    return bad

def bundle_serial(doc):
    """When a list that already passed verify_bundle was signed (0 if it doesn't say)."""
    try: n = json.loads(base64.b64decode(doc["payload"])).get("serial", 0)
    except (ValueError, KeyError, TypeError, AttributeError): return 0
    return n if isinstance(n, int) else 0

def verify_bundle(doc, keys=None):
    """A signed bundle {format, payload(b64), signature(b64)} -> list of recipes, or None. Never raises."""
    keys = keys if keys is not None else [k for k in OUTBREAK_PUBLIC_KEYS if re.fullmatch(r"[0-9a-f]{64}", k)]
    try:
        if not isinstance(doc, dict) or doc.get("format") != FORMAT: return None
        payload = base64.b64decode(doc["payload"], validate=True); sig = base64.b64decode(doc["signature"], validate=True)
    except (ValueError, KeyError, TypeError): return None
    if not keys or not any(ed25519verify.verify(bytes.fromhex(k), payload, sig) for k in keys): return None
    try: p = json.loads(payload.decode("utf-8"))
    except (ValueError, UnicodeDecodeError): return None
    if not isinstance(p, dict) or p.get("format") != FORMAT or not isinstance(p.get("recipes"), list): return None
    return p["recipes"]

def load(quiet=False):
    rec = {}
    for f in sorted(glob.glob(os.path.join(BUILTIN, "*.json"))):
        try: r = json.load(open(f, encoding="utf-8"))
        except (OSError, ValueError): log(f"unreadable {f}"); continue
        if validate(r): log(f"refused {f}: {validate(r)}"); continue
        rec[r["id"]] = r
    try: doc = json.load(open(CACHE, encoding="utf-8"))
    except (OSError, ValueError): doc = None
    if doc is not None:
        got = verify_bundle(doc)
        if got is None:
            if not quiet: say("  !! The downloaded outbreak list no longer matches its signature; ignoring it.")
        else:
            for r in got:
                if not validate(r): rec[r["id"]] = r
    return rec

# ---------------------------------------------------------------- where is Windows?
def find_windows_root(arg=None):
    """Return (root, offline). root is the folder that holds Windows\\ (e.g. 'D:\\' or a test dir)."""
    if arg:
        if OS == "Windows" and re.fullmatch(r"[A-Za-z]:", arg): arg += "\\"
        if not os.path.isdir(mp(arg, "C:\\Windows")): raise Nope(f"There is no Windows folder in {arg}. Give the drive or folder that holds Windows.")
        return arg, True
    env = os.environ.get("UNBRICK_WINDOWS_ROOT")
    if env: return env, True
    if OS != "Windows": return None, False
    sysdrive = os.environ.get("SystemDrive", "C:")
    if sysdrive.upper() == "X:":   # WinPE / the boot menu: the real Windows is on another letter
        for L in "CDEFGHIJKLMNOPQRSTUVWYZ":
            if os.path.isfile(f"{L}:\\Windows\\System32\\config\\SYSTEM"): return f"{L}:\\", True
        return None, True
    return sysdrive + "\\", False

def mp(root, winpath):
    """Map a recipe path like C:\\Windows\\... onto root."""
    rel = re.sub(r"^[A-Za-z]:[\\/]", "", winpath).replace("\\", "/")
    if OS == "Windows": return os.path.join(root, rel.replace("/", "\\"))
    return os.path.join(root, *rel.split("/"))

def find(root, winpath):
    """Files matching a recipe path under root. The folder's own name is taken as it is ("[Disk]" is not a pattern),
    and capitals don't matter, as in Windows, also when its disk is opened from Linux."""
    pat = mp(glob.escape(root), winpath)
    if OS != "Windows":
        keep = len(glob.escape(root))
        pat = pat[:keep] + re.sub(r"[A-Za-z]", lambda m: f"[{m.group(0).lower()}{m.group(0).upper()}]", pat[keep:])
    return glob.glob(pat)

# ---------------------------------------------------------------- detect (read-only)
class Ctx:
    def __init__(self, root, offline):
        self.root, self.offline = root, offline; self._adb = None; self._dumps = None
    def adb_props(self):
        if self._adb is None:
            self._adb = []
            adb = shutil.which("adb")
            d = {"Darwin": "Mac", "Windows": "Windows"}.get(OS, "Linux")
            p = os.path.join(STICK, "Tools", d, "platform-tools", "adb" + (".exe" if OS == "Windows" else ""))
            if os.path.isfile(p): adb = p
            if adb:
                for ln in run([adb, "devices"], 15)[1].splitlines()[1:]:
                    m = re.match(r"(\S+)\s+device$", ln.strip())
                    if m:
                        o = run([adb, "-s", m.group(1), "shell", "getprop"], 20)[1]
                        self._adb.append(dict(re.findall(r"^\[([^\]]+)\]: \[([^\]]*)\]", o, re.M)))
        return self._adb
    def bugchecks(self):
        """Blue screen codes seen, or None when Windows won't let us look (not an administrator)."""
        if self._dumps is None:
            self._dumps = set(); self._dumps_ok = True
            for d in find(self.root, r"C:\Windows\Minidump") if self.root else []:
                try: os.listdir(d)
                except OSError: self._dumps_ok = False
            for f in find(self.root, r"C:\Windows\Minidump\*.dmp")[-200:] if self.root else []:
                c = read_bugcheck(f)
                if c is not None: self._dumps.add(c)
        return self._dumps if self._dumps_ok else None

def read_bugcheck(path):
    """BugCheckCode from a Windows minidump header (DUMP_HEADER64 at 0x38, DUMP_HEADER32 at 0x28)."""
    try:
        with open(path, "rb") as f: h = f.read(0x40)
        if h[:8] == b"PAGEDU64": return struct.unpack_from("<I", h, 0x38)[0]
        if h[:8] == b"PAGEDUMP": return struct.unpack_from("<I", h, 0x28)[0]
    except (OSError, struct.error): pass
    return None

def _utc(s): return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()

def check(c, ctx):
    """True / False / None (can't tell here). Never changes anything."""
    t = c["type"]
    if t in ("all", "any"):
        res = [check(s, ctx) for s in c.get("checks", [])]
        if t == "all": return False if False in res else (None if None in res else True)
        return True if True in res else (None if None in res else False)
    if t == "os":
        want = c.get("is")
        if want == "windows": return bool(ctx.root)
        return {"mac": "Darwin", "linux": "Linux"}.get(want) == OS and not ctx.root
    if t in ("file_glob", "path_exists", "driver_present"):
        if t == "driver_present": pat = r"C:\Windows\System32\drivers" + "\\" + c["name"]
        else: pat = c.get("path", "")
        if pat[:2].upper() == "C:":
            if not ctx.root: return False
            files = find(ctx.root, pat)
        else:
            if ctx.root and ctx.offline: return False
            files = glob.glob(pat)
        files = [f for f in files if not f.endswith(SUFFIX)]
        rng = c.get("mtime_utc_range")
        if rng: files = [f for f in files if _utc(rng[0]) <= os.path.getmtime(f) <= _utc(rng[1])]
        return bool(files)
    if t == "kb_installed":
        if not ctx.root: return False
        kb = c["kb"].upper()
        if find(ctx.root, rf"C:\Windows\servicing\Packages\*{kb}*.mum"): return True
        if OS == "Windows" and not ctx.offline:
            rc, o = run(["powershell", "-NoProfile", "-Command", f"Get-HotFix -Id {kb} -ErrorAction SilentlyContinue"], 60)
            return kb in o.upper()
        return False
    if t == "windows_build":
        if not ctx.root: return False
        if OS == "Windows" and not ctx.offline:
            b = sys.getwindowsversion().build
            return c.get("min", 0) <= b <= c.get("max", 10**9)
        return None
    if t == "service_present":
        if not ctx.root: return False
        if OS == "Windows" and not ctx.offline:
            return run(["sc", "query", c["name"]], 20)[0] == 0
        return None
    if t == "bugcheck":
        if not ctx.root: return False
        codes = {int(x, 16) if isinstance(x, str) else x for x in c["codes"]}
        have = ctx.bugchecks()
        return None if have is None else bool(codes & have)
    if t == "android":
        for p in ctx.adb_props():
            model = p.get("ro.product.model", ""); fp = p.get("ro.build.fingerprint", "")
            if re.search(c.get("model", ".*"), model, re.I) and re.search(c.get("fingerprint", ".*"), fp, re.I): return True
        return False
    if t == "linux_kernel":
        if OS != "Linux" or ctx.root: return False
        return bool(re.search(c["regex"], platform.release()))
    if t == "router_model": return None   # can't be read from here: the person checks the label
    return None

# ---------------------------------------------------------------- scan
def scan(recipes, ctx, quiet=False):
    hits, maybe, unsure = [], [], []
    if not quiet:
        say(f"Checking for {len(recipes)} known faults that broke many devices at once, each with a published fix...")
        if ctx.offline: say(f"  Windows: {'found at ' + ctx.root + ' (from outside)' if ctx.root else 'not found on any drive'}")
    for r in sorted(recipes.values(), key=lambda r: r["date"]):
        res = check(r["detect"], ctx)
        if res is True: hits.append(r)
        elif res is None: (maybe if r.get("ask_if_unknown") else unsure).append(r)
    remember(hits)
    if quiet: return hits
    for r in hits: say(f"  !! This {'phone' if 'android' in r['platforms'] else 'device' if 'windows' not in r['platforms'] else 'PC'} matches: {r['title']}"); say("     " + r.get("summary", ""))
    for r in unsure: say(f"  !! Couldn't check for: {r['title']}. Run Unbrick as administrator and try again.")
    if maybe and not hits:
        say("  Not checked, because Unbrick can't see them from here. If you own one that stopped working, use Fix with its id for the steps:")
        for r in maybe: say(f"     {r['id']}   {r['title']}")
    if not recipes: say("  !! The outbreak list is missing from the stick, so nothing was checked. Prepare the stick again.")
    elif hits: say("  Next: press Fix (" + " or ".join(f"outbreak.py fix {r['id']}" for r in hits) + ")")
    else: say(f"  OK No known outbreak matches ({len(recipes) - len(maybe) - len(unsure)} checked; phones only if one is plugged in and unlocked).")
    return hits

def remember(hits):
    """For the app's main screen."""
    try:
        os.makedirs(HOME, exist_ok=True)
        with open(LAST, "w") as f: json.dump({"when": time.strftime("%F %H:%M"), "matches": [{"id": r["id"], "title": r["title"]} for r in hits]}, f)
    except OSError: pass

def show(r):
    say(f"{r['title']}  ({r['date']}; {', '.join(r['platforms'])})")
    if r.get("summary"): say("  " + r["summary"])
    say("  Fix, in order:")
    for i, s in enumerate(r["fix"], 1): say(f"   {i}. " + describe(s))
    for n in r.get("notes", []): say("  Note: " + n)
    say("  Sources:"); [say("   - " + u) for u in r["sources"]]

def describe(s):
    a = s["action"]
    if a == "rename_file": return f"Set aside {s['glob']} (renamed to *{SUFFIX}, not deleted)"
    if a == "uninstall_kb": return f"Remove Windows update {s['kb']}"
    if a == "disable_service": return f"Switch off the service/driver '{s['name']}' at start-up"
    if a == "revert_pending": return "Undo a half-installed Windows update (DISM /RevertPendingActions)"
    if a == "set_registry": return f"Set {s['hive']}\\{s['key']}\\{s['name']} = {s['value']}"
    return "(guide) " + " ".join(s.get("steps", [])) if isinstance(s.get("steps"), list) else "(guide) " + s.get("text", "")

# ---------------------------------------------------------------- fix / undo
def load_state():
    try:
        with open(STATE) as f: st = json.load(f)
        return st if isinstance(st, dict) else {}
    except (OSError, ValueError): return {}
def save_state(s):
    os.makedirs(HOME, exist_ok=True); tmp = STATE + ".tmp"
    with open(tmp, "w") as f: json.dump(s, f, indent=1)
    os.replace(tmp, STATE)

def reg_hive(ctx, hive):
    """Registry path prefix for SYSTEM/SOFTWARE, loading the offline hive if needed. Returns (prefix, unload)."""
    if OS != "Windows": raise Nope("Registry changes need Windows (normal or the boot menu).")
    if not ctx.offline:
        base = "HKLM\\" + hive
        if hive == "SYSTEM": base += "\\CurrentControlSet"
        return base, None
    k = "HKLM\\UNBRICK_" + hive
    rc, o = run(["reg", "load", k, mp(ctx.root, rf"C:\Windows\System32\config\{hive}")])
    if rc != 0: raise Nope(f"Couldn't open the offline registry: {o.strip()[:200]}")
    cs = reg_get(k + "\\Select", "Default") if hive == "SYSTEM" else None      # the set Windows will start with; not always 001
    cs = int(cs[1], 16) if cs and re.fullmatch(r"0x[0-9a-fA-F]{1,3}", cs[1]) else 1
    return k + (f"\\ControlSet{cs:03d}" if hive == "SYSTEM" else ""), (lambda: run(["reg", "unload", k]))

def reg_get(key, name):
    rc, o = run(["reg", "query", key, "/v", name])
    m = re.search(rf"^\s*{re.escape(name)}\s+(REG_\w+)[ \t]*(.*)$", o, re.M)
    return (m.group(1), m.group(2).strip()) if rc == 0 and m else None

def reg_set(key, name, typ, val):
    if typ == "REG_DWORD" and isinstance(val, str) and val.startswith("0x"): val = str(int(val, 16))
    return run(["reg", "add", key, "/v", name, "/t", typ, "/d", str(val), "/f"])[0] == 0

def do_step(s, ctx, done):
    a = s["action"]
    if a == "guide":
        for i, line in enumerate(s.get("steps", []), 1): say(f"     {i}. {line}")
        return
    if not ctx.root: raise Nope("This step needs the Windows drive. Run from Windows, the Unbrick boot menu, or give --root.")
    if a == "rename_file":
        files = [f for f in find(ctx.root, s["glob"]) if not f.endswith(SUFFIX)]
        rng = s.get("mtime_utc_range")   # only the bad version, if the recipe says which
        if rng: files = [f for f in files if _utc(rng[0]) <= os.path.getmtime(f) <= _utc(rng[1])]
        if not files: say(f"  OK nothing to set aside for {s['glob']}"); return
        for f in files:
            if os.path.exists(f + SUFFIX): say(f"  !! {os.path.basename(f) + SUFFIX} is already there, so {f} was left alone"); continue
            os.rename(f, f + SUFFIX); done.append({"action": "rename_file", "from": f, "to": f + SUFFIX})
            say(f"  FIXED set aside {f} -> {os.path.basename(f) + SUFFIX}")
    elif a == "revert_pending":
        cmd = ["dism", f"/Image:{ctx.root}", "/Cleanup-Image", "/RevertPendingActions"] if ctx.offline else \
              ["dism", "/Online", "/Cleanup-Image", "/RevertPendingActions"]
        if OS != "Windows": raise Nope("DISM needs Windows or the Unbrick Windows boot menu.")
        rc, o = run(cmd, 3600); say("  " + ("FIXED pending update actions reverted" if rc == 0 else f"!! DISM said: {o.strip()[-200:]}"))
        if rc == 0: done.append({"action": "revert_pending"})
    elif a == "uninstall_kb":
        if OS != "Windows": raise Nope("Removing a Windows update needs Windows or the Unbrick Windows boot menu.")
        kb = s["kb"]
        if ctx.offline:
            mums = find(ctx.root, rf"C:\Windows\servicing\Packages\*{kb}*.mum")
            if not mums: say(f"  OK {kb} isn't installed"); return
            names = sorted({os.path.basename(m)[:-4] for m in mums})
            rcs = [run(["dism", f"/Image:{ctx.root}", "/Remove-Package", f"/PackageName:{n}"], 3600)[0] for n in names]
            rc = next((x for x in rcs if x not in (0, 3010)), 0)
        else:
            rc, o = run(["wusa", "/uninstall", f"/kb:{kb[2:]}", "/quiet", "/norestart"], 3600)
        say(f"  {'FIXED removed' if rc in (0, 3010) else '!! could not remove'} {kb}")
        if rc in (0, 3010): done.append({"action": "uninstall_kb", "kb": kb})
    elif a in ("disable_service", "set_registry"):
        hive = "SYSTEM" if a == "disable_service" else s["hive"]
        pre, unload = reg_hive(ctx, hive)
        try:
            if a == "disable_service": key, name, typ, val = pre + "\\Services\\" + s["name"], "Start", "REG_DWORD", 4
            else: key, name, typ, val = pre + "\\" + s["key"].lstrip("\\"), s["name"], s.get("type", "REG_DWORD"), s["value"]
            old = reg_get(key, name)
            if reg_set(key, name, typ, val):
                done.append({"action": "set_registry", "hive": hive, "key": key[len(pre):], "name": name, "old": old})
                say(f"  FIXED {name} set to {val} in {key[len(pre):]}")
            else: say(f"  !! couldn't change {key}")
        finally:
            if unload: unload()

def fix(recipes, rid, ctx, confirm):
    if rid == "matched":
        hits = scan(recipes, ctx, quiet=True)
        if not hits: scan(recipes, ctx); return
        for r in hits: fix(recipes, r["id"], ctx, confirm)
        return
    r = recipes.get(rid)
    if not r: raise Nope(f"No recipe called {rid}. See: outbreak.py list")
    if confirm == "FIX": say(r["title"])      # already said yes: no need for the whole recipe again
    else: show(r)
    if any(s["action"] != "guide" for s in r["fix"]):
        if check(r["detect"], ctx) is False: say("  Note: this computer doesn't look affected; the steps will probably find nothing to do.")
        if confirm != "FIX":
            if sys.stdin.isatty():
                if input("  Type FIX to go ahead: ").strip() != "FIX": raise Nope("Nothing changed.")
            else: raise Nope("Nothing changed. To run it: outbreak.py fix " + rid + " --confirm FIX")
    done = []; st = load_state()
    if any(s["action"] != "guide" for s in r["fix"]):
        try: save_state(st)
        except OSError: raise Nope("Nothing changed: the way back couldn't be written down (the stick is full or read-only).")
    try:
        for s in r["fix"]: do_step(s, ctx, done)
    finally:
        if done:
            st.setdefault(rid, []).append({"when": time.strftime("%F %T"), "root": ctx.root, "offline": ctx.offline, "done": done}); save_state(st)
            say(f"  Undo puts it back (outbreak.py undo {rid})")
            scan(recipes, Ctx(ctx.root, ctx.offline), quiet=True)      # the app's main screen shows what the last scan found
    for n in r.get("after", []): say("  Next: " + n)

def undo(recipes, rid, ctx):
    st = load_state()
    if rid in ("", "matched"): rid = max((k for k in st if st[k]), key=lambda k: st[k][-1].get("when", ""), default="")   # the most recent fix
    runs = st.get(rid) or []
    if not runs: raise Nope("Nothing to undo: no outbreak fix has changed anything on this computer." if not rid else f"Nothing to undo for {rid}.")
    last = runs.pop(); left = []
    for d in reversed(last["done"]):
        a = d["action"]
        if a == "rename_file":
            try:
                if os.path.exists(d["from"]) or not os.path.exists(d["to"]): raise OSError
                os.rename(d["to"], d["from"]); say(f"  UNDONE put back {d['from']}")
            except OSError: left.append(d); say(f"  !! couldn't put back {d['from']} (moved, already there, or its drive isn't open)")
        elif a == "set_registry":
            ctx2 = Ctx(last["root"], last["offline"]); pre, unload = reg_hive(ctx2, d["hive"])
            try:
                key = pre + d["key"]
                if d["old"]: good = reg_set(key, d["name"], d["old"][0], d["old"][1])
                else: good = run(["reg", "delete", key, "/v", d["name"], "/f"])[0] == 0
                if good: say(f"  UNDONE {d['name']} " + (f"back to {d['old'][1]}" if d["old"] else "removed"))
                else: left.append(d); say(f"  !! couldn't put back {d['name']} in {d['key']}")
            finally:
                if unload: unload()
        elif a == "uninstall_kb": say(f"  {d['kb']} was removed; Windows Update will offer it (or its fixed successor) again.")
        elif a == "revert_pending": say("  The half-installed update was cancelled; Windows Update will retry it.")
    for s in (recipes.get(rid) or {}).get("undo", []):
        if s["action"] == "guide":
            for i, line in enumerate(s.get("steps", []), 1): say(f"     {i}. {line}")
    if left: runs.append(dict(last, done=left[::-1])); say(f"  What is left can be tried again: outbreak.py undo {rid}")
    st[rid] = runs; save_state(st); scan(recipes, Ctx(last["root"], last["offline"]), quiet=True)

# ---------------------------------------------------------------- update
def update(server):
    url = server.rstrip("/") + "/outbreaks"
    say(f"Fetching new outbreak recipes from {url}")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "unbrick-outbreak/1"})
        raw = urllib.request.urlopen(req, timeout=20).read(4 * 1024 * 1024)
        doc = json.loads(raw.decode("utf-8"))
    except Exception as e: raise Nope(f"Couldn't reach the Unbrick server ({type(e).__name__}). Nothing changed.")
    got = verify_bundle(doc)
    if got is None: raise Nope("The list's signature doesn't match Unbrick's key, so it was thrown away. Nothing changed.")
    try: have = json.load(open(CACHE, encoding="utf-8"))
    except (OSError, ValueError): have = None
    if have is not None and verify_bundle(have) is not None and bundle_serial(doc) < bundle_serial(have):
        raise Nope("The server sent an older list than the one on this stick, so the newer one was kept. Nothing changed.")
    ok = [r for r in got if not validate(r)]
    say(f"  Signature checked. {len(ok)} recipe(s) accepted" + (f", {len(got) - len(ok)} refused (not allowed actions)." if len(ok) < len(got) else "."))
    try:
        os.makedirs(HOME, exist_ok=True)
        tmp = CACHE + ".tmp"
        with open(tmp, "w") as f: json.dump(doc, f)
        os.replace(tmp, CACHE)
    except OSError: raise Nope("The new list couldn't be saved (the stick is full or read-only). The old one is still in use.")
    for r in ok: say(f"  - {r['date']}  {r['title']}")

def main():
    a = sys.argv[1:]; opt = {}
    for k in ("--root", "--confirm", "--server"):
        if k in a: i = a.index(k); opt[k] = a[i + 1] if i + 1 < len(a) else ""; del a[i:i + 2]
    cmd = a[0] if a else "scan"; arg = a[1] if len(a) > 1 else ""
    try:
        if "--root" in opt and not opt["--root"]: raise Nope("Say which folder after --root.")
        root, offline = find_windows_root(opt.get("--root"))
        ctx = Ctx(root, offline)
        if cmd == "update": update(opt.get("--server") or os.environ.get("UNBRICK_OUTBREAK_SERVER") or DEFAULT_SERVER); return 0
        recipes = load()
        if cmd == "scan": scan(recipes, ctx)
        elif cmd == "list":
            for r in sorted(recipes.values(), key=lambda r: r["date"]): say(f"  {r['date']}  {r['id']:<34} {r['title']}")
        elif cmd == "show":
            if arg not in recipes: raise Nope(f"No recipe called {arg}.")
            show(recipes[arg])
        elif cmd == "fix": fix(recipes, arg or "matched", ctx, opt.get("--confirm", ""))
        elif cmd == "undo": undo(recipes, arg, ctx)
        else: raise Nope(__doc__)
    except Nope as e: say(f"  {e}"); return 2
    except OSError as e: log(repr(e)); say(f"  !! Stopped: {e.strerror or 'a file could not be changed'} ({e.filename or 'unknown file'}). Steps already done can be undone."); return 1
    except KeyboardInterrupt: say("  Stopped."); return 130
    return 0

if __name__ == "__main__": sys.exit(main())
