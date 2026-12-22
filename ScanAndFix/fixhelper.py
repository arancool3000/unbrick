#!/usr/bin/env python3
"""Fix assistant: type the problem in plain words, get the best step-by-step guide
from Guides/fix plus the Unbrick tool to run. Offline TF-IDF + synonym ranker.
Optional: if ANTHROPIC_API_KEY (env or the stick's ai-keys.conf) is set, it can ask
Claude for a tailored answer with --ai. Read-only: never changes the computer.

  python3 fixhelper.py "my laptop wont connect to wifi"
  python3 fixhelper.py --ai "mac stuck on apple logo"
  python3 fixhelper.py --top 3 "printer offline"
"""
import json, math, os, platform, re, shutil, sys, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
GUIDES = os.path.join(STICK, "Guides", "fix")
if not os.path.isdir(GUIDES):
    GUIDES = os.path.join(os.path.dirname(HERE), "Guides", "fix")

STOP = set("a an the my is it to of and or on in i me im i'm its it's this that with for be was are at can cant can't wont won't not no do does doesnt doesn't dont don't just keeps keep any some when what how why help please computer pc laptop isnt wasnt didnt has have had get gets got getting so very really all goes going been being from then than there here".split()) - {"no", "not"}
SYN = {  # word -> canonical words added to the query
    "wifi": "wifi wi-fi internet wireless", "wi-fi": "wifi internet wireless", "internet": "internet wifi",
    "online": "internet", "net": "internet", "router": "wifi internet",
    "slow": "slow sluggish", "laggy": "slow", "lag": "slow", "lagging": "slow", "sluggish": "slow",
    "beachball": "beachball slow", "rainbow": "beachball",
    "bsod": "blue screen bsod", "blue": "blue", "crashes": "crash", "crashed": "crash", "crashing": "crash",
    "boot": "boot start startup", "start": "start", "starting": "start", "turn": "start", "loop": "loop restarting",
    "restarts": "restarting", "rebooting": "restarting",
    "apple": "apple", "logo": "logo", "question": "question", "folder": "folder",
    "sound": "sound audio", "audio": "audio sound", "speaker": "speakers sound", "speakers": "sound",
    "printer": "printer print", "print": "printer print", "printing": "printer print",
    "full": "full space", "space": "space storage", "storage": "storage space",
    "frozen": "frozen not responding", "freeze": "frozen", "freezes": "frozen", "unresponsive": "frozen",
    "update": "update", "updates": "update", "updating": "update",
    "drive": "drive", "usb": "usb", "stick": "usb stick", "external": "external",
    "battery": "battery", "charge": "charge charging", "charging": "charging charge",
    "hot": "hot overheating", "heat": "overheating", "overheat": "overheating", "fan": "fan",
    "popups": "pop ups popups adware", "pop-ups": "popups adware", "ads": "ads adware", "scam": "scam scareware",
    "homepage": "homepage hijacked", "redirect": "redirect hijacked", "redirects": "redirect hijacked",
    "bluetooth": "bluetooth", "airpods": "airpods bluetooth headphones", "headphones": "headphones",
    "screen": "screen display", "monitor": "monitor display", "flicker": "flickering", "flickers": "flickering",
    "touchpad": "touchpad trackpad", "trackpad": "trackpad touchpad", "mouse": "mouse",
    "email": "email mail", "emails": "email", "outlook": "outlook email",
    "backup": "backup", "backups": "backup",
    "activation": "activate activation", "activate": "activate activation",
    "virus": "virus malware", "hacked": "hacked malware", "malware": "malware",
    "deleted": "deleted lost recover", "lost": "lost deleted", "recover": "recover",
    "webcam": "webcam camera", "mic": "microphone mic",
    "mac": "mac", "macbook": "mac", "imac": "mac", "windows": "windows", "win11": "windows",
}
OS_WORDS = {"mac": "Mac", "macbook": "Mac", "imac": "Mac", "macos": "Mac", "apple": "Mac",
            "windows": "Windows", "win11": "Windows", "win10": "Windows", "dell": "Windows", "hp": "Windows", "lenovo": "Windows",
            "surface": "Windows", "acer": "Windows", "asus": "Windows", "cortana": "Windows"}

# What the question is about. A laptop guide is no use for a phone, so each guide about something else is only offered
# when that thing is what the question names first. (kind, words, what to call it, its Unbrick tools, more help)
APPLE_HELP = "Apple's own steps for every iPhone and iPad problem: support.apple.com"
KINDS = [
    ("iphone", r"iphones?|ipads?|ipods?|ios", "an iPhone or iPad", ("iosrestore", "phones", "phonebackups"), APPLE_HELP),
    ("android", r"androids?|galaxy|samsung(?! (?:tv|laptop|ssd|monitor|printer))|pixel|oneplus|xiaomi|redmi|huawei|motorola|moto g\d*|(?:smart|mobile )?phones?|mobile|tablet",
     "a phone or tablet", ("bootloop", "phonereviver", "phones"),
     "A phone that won't charge: try another cable and plug, and clean fluff out of the socket gently with a wooden toothpick, with the phone off. "
     "If it's an iPhone, type iPhone in the question."),
    ("console", r"ps[345]|playstation|xbox|nintendo(?: switch)?|(?:my|the) switch|joy-?cons?", "a games console", ("consolerescue", "consoles"), "Guide/Consoles-and-TVs.md on the stick"),
    ("tv", r"tvs?|television|telly|roku|chromecast|fire ?stick", "a TV", ("tvrescue", "consoles", "projector"), "Guide/Consoles-and-TVs.md on the stick"),
    ("board", r"(?:smart|touch|interactive|white) ?-?(?:white)?boards?|interactive panel|promethean|activpanel|clevertouch", "a touch board", ("touchboard",), ""),
    ("kiosk", r"kiosks?|signage|menu boards?|self[- ]service", "a kiosk or public screen", ("kioskguard",), ""),
    ("chromebook", r"chromebooks?|chromeos|chrome os", "a Chromebook", ("chromebook",), "Guide/Chromebook.md on the stick"),
    ("kindle", r"kindles?|kobo|e-?readers?", "an e-reader", ("kindle",), ""),
    ("car", r"cars?|van|check[- ]engine|engine light|obd(?:-?ii|2)?", "a car", ("car",), "Guide/Cars.md on the stick"),
    ("3dprinter", r"3d ?-?print\w*|bambu|creality|ender|filament|nozzle|klipper", "a 3D printer", ("printer", "bambu"), "Guide/Printers.md and Guide/Bambu.md on the stick"),
    ("computer", r"computers?|pcs?|laptops?|desktop|macs?|macbooks?|imacs?|windows|win1[01]|linux|raspberry|chrome|browser|printers?|projectors?|airpods?|headphones?|webcams?", "", (), ""),
]
ABOUT = {"phone-bootloop": ("android",), "tv-bootloop": ("tv",), "console-wont-start": ("console",), "touchboard": ("board",),
         "kiosk-screens": ("kiosk",), "projector": ("computer", "tv")}   # every other guide is about a computer


def subject(question):
    """The kind of thing the question is about: the first one it names ("the wifi works on my phone but not my laptop" is a laptop)."""
    t = re.sub(r"\b(?:works?|working|fine|ok|okay) (?:fine |ok )?(?:on|with|from) (?:my |the |our )?[\w-]+", " ", clean(question))
    found = [(m.start(), -len(m.group()), k) for k, rx, *_ in KINDS for m in [re.search(r"\b(?:%s)\b" % rx, t)] if m]
    return min(found)[2] if found else "computer"


def clean(s):
    return s.lower().replace("\u2019", "'").replace("wi-fi", "wifi").replace("'", "")


def toks(s):
    return [w for w in re.findall(r"[a-z0-9]+", clean(s)) if w not in STOP]


def stem(w):
    for suf in ("ing", "ed", "es", "s"):
        if len(w) > 4 and w.endswith(suf):
            w = w[: -len(suf)]; break
    return w[:-1] if len(w) > 4 and (w[-1] == "e" or w[-1] == w[-2]) else w


def pairs(s):
    """Neighbouring words, small words included, so "won't charge" and "won't open" stay different."""
    w = [stem(x) for x in re.findall(r"[a-z0-9]+", clean(s)) if x not in ("my", "the", "a", "an", "is", "to", "on", "in", "it", "and", "of", "i", "its")]
    return set(zip(w, w[1:]))


def index(d, head, body):
    d["head"] = {stem(w) for w in toks(head)}; d["bag"] = d["head"] | {stem(w) for w in toks(body)}; d["pairs"] = pairs(head)
    return d


def load():
    docs = []
    for f in sorted(os.listdir(GUIDES)) if os.path.isdir(GUIDES) else []:
        if not f.endswith(".md") or f.startswith("."):
            continue
        try:
            with open(os.path.join(GUIDES, f), encoding="utf-8", errors="replace") as fh: text = fh.read()
        except OSError: continue
        if not text.strip(): continue
        meta = dict(re.findall(r"^(keywords|os|tool): (.*)$", text, re.M))
        title = text.splitlines()[0].lstrip("# ").strip()
        docs.append(index({"id": f[:-3], "title": title, "os": meta.get("os", "Both"), "tool": meta.get("tool", ""), "text": text},
                          title + " , " + meta.get("keywords", ""), text))
    return docs


def load_tools():
    """Unbrick's own tools (the cards in gui.html) and the third-party tools (thirdparty.json), as searchable docs,
    so "I want to ..." finds the tool to use as well as the guide."""
    here = os.path.dirname(os.path.abspath(__file__)); out = {}
    try:
        with open(os.path.join(here, "gui.html"), encoding="utf-8", errors="replace") as fh: html_ = fh.read()
        for tid, name, desc, only in re.findall(r"^\s*\[\s*'([a-z0-9_]+)'\s*,\s*'((?:[^'\\]|\\.)*)'\s*,\s*'((?:[^'\\]|\\.)*)'\s*,\s*\[[^\]]*\](?:\s*,\s*'(\w+)')?", html_, re.M):
            name, desc = name.replace("\\'", "'"), desc.replace("\\'", "'")
            if tid == "fixhelper": continue   # that's this
            out[tid] = index({"id": tid, "title": name, "os": "Both", "only": only, "kind": "Unbrick", "text": desc}, name, desc)
    except OSError: pass
    out = list(out.values())
    for fname, os_ in (("thirdparty.json", "Windows"), ("thirdparty-mac.json", "Mac"), ("thirdparty-linux.json", "Linux")):
      try:
        with open(os.path.join(here, fname), encoding="utf-8") as fh: tools = json.load(fh)["tools"]
        for t in tools:
            body = t.get("what", "") + " " + " ".join(t.get("how", []))
            out.append(index({"id": t["id"], "title": t["name"], "os": os_, "kind": "Third-party", "cat": t.get("cat", ""),
                        "text": body, "how": t.get("how", []), "pe": t.get("pe"), "manual": t.get("manual"), "page": t.get("page"),
                        "needs": t.get("needs"), "apt": t.get("apt"), "builtin": t.get("builtin")}, t["name"] + " " + t.get("cat", ""), body))
      except (OSError, ValueError, KeyError): pass
    return out


def rank(query, docs, os_hint=None):
    q = toks(query); kind = subject(query); qp = pairs(query)
    exact = {stem(w) for w in q}
    near = {stem(w) for t in q for w in SYN.get(t, "").split()} - exact
    n = len(docs) or 1
    df = {}
    for d in docs:
        for w in d["bag"]:
            df[w] = df.get(w, 0) + 1
    want_os = next((OS_WORDS[t] for t in q if t in OS_WORDS), os_hint)
    out = []
    for d in docs:
        s = 0.0
        for words, weight in ((exact, 1.0), (near, 0.6)):
            for w in words:
                if w in d["bag"]: s += weight * math.log(1 + n / df[w]) * (1.0 if w in d["head"] else 0.3)
        s += 2.0 * len(qp & d["pairs"])
        s /= (1 + len(d["head"])) ** 0.15   # a long keyword list shouldn't win just by being long
        if want_os and d["os"] in ("Windows", "Mac", "Linux") and d["os"] != want_os:
            s *= 0.4
        if d.get("kind") is None and kind not in ABOUT.get(d["id"], ("computer",)):
            s = 0.0   # a guide about something else entirely
        out.append((s, d))
    out.sort(key=lambda x: -x[0])
    return out


def machine():
    info = {"os": platform.system(), "version": platform.mac_ver()[0] or platform.release(), "machine": platform.machine()}
    try:
        du = shutil.disk_usage("C:\\" if os.name == "nt" else "/")
        info["free_gb"] = round(du.free / 1e9, 1)
        info["free_pct"] = round(100 * du.free / du.total)
    except Exception:
        pass
    try:
        if os.path.exists("/proc/uptime"):
            info["uptime_days"] = round(float(open("/proc/uptime").read().split()[0]) / 86400, 1)
        elif platform.system() == "Darwin":
            import subprocess
            out = subprocess.run(["sysctl", "-n", "kern.boottime"], capture_output=True, text=True, timeout=5).stdout
            m = re.search(r"sec = (\d+)", out)
            if m:
                info["uptime_days"] = round((time.time() - int(m.group(1))) / 86400, 1)
        elif os.name == "nt":
            import ctypes
            info["uptime_days"] = round(ctypes.windll.kernel32.GetTickCount64() / 86400000, 1)
    except Exception:
        pass
    return info


def tips(info):
    t = []
    if info.get("free_pct") is not None and info["free_pct"] < 10:
        t.append(f"This computer has only {info['free_gb']} GB ({info['free_pct']}%) free: low space alone causes slowness, failed updates and crashes. Run Disk space doctor first.")
    if info.get("uptime_days", 0) > 7:
        t.append(f"It hasn't restarted for {info['uptime_days']} days: a restart fixes a lot. Do that first.")
    return t


def api_key():
    k = os.environ.get("ANTHROPIC_API_KEY")
    if k:
        return k
    conf = os.path.join(STICK, "ai-keys.conf")
    try:
        with open(conf, encoding="utf-8", errors="replace") as fh: m = re.search(r"^\s*(?:export\s+)?ANTHROPIC_API_KEY=['\"]?([^'\"\s]+)", fh.read(), re.M)
        return m.group(1) if m else None
    except OSError:
        return None


def ask_claude(question, top, info, key):
    ctx = "\n\n---\n\n".join(d["text"] for _, d in top)
    body = {"model": "claude-opus-5-5", "max_tokens": 1200,
            "system": "You help a volunteer fix someone else's Windows or Mac computer. Use the guides given; be short, step by step, safest first, real menu paths. Name the Unbrick tool to run. Never give password-bypass or activation-cracking steps. Say when to stop and get a professional.",
            "messages": [{"role": "user", "content": f"Computer: {json.dumps(info)}\n\nProblem: {question}\n\nGuides:\n{ctx}"}]}
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=json.dumps(body).encode(),
                                 headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as r:
        data = json.load(r)
    return "".join(b.get("text", "") for b in data.get("content", []))


SURE = 1.9   # below this the best guide is a guess


def reachable(d, host):
    """Is this Unbrick card shown on this computer? (gui.html hides the Windows-only and Linux-only ones elsewhere)"""
    return {"win": host == "Windows", "linux": host == "Linux", "nix": host != "Windows"}.get(d.get("only") or "", True)


def main(argv):
    try: sys.stdout.reconfigure(errors="replace")   # an old Windows code page can't show every character
    except (AttributeError, ValueError): pass
    use_ai = "--ai" in argv or os.environ.get("FIX_AI") == "1"
    want_json = "--json" in argv
    top_n = 1
    args = []
    it = iter(argv)
    for a in it:
        if a == "--top":
            try: top_n = max(1, int(next(it, "1")))
            except ValueError: print("--top needs a number, e.g. --top 3"); return 2
        elif not a.startswith("--"):
            args.append(a)
    question = " ".join(args).strip()
    if not question:
        print("Type the problem in plain words, e.g.: fixhelper.py \"laptop won't connect to wifi\"")
        return 2
    docs = load()
    if not docs:
        print("No guides found in " + GUIDES)
        return 1
    info = machine()
    host = {"Darwin": "Mac", "Windows": "Windows", "Linux": "Linux"}.get(info["os"], info["os"])
    hint = os.environ.get("FIX_OS") or (host if host in ("Mac", "Windows") else None)  # FIX_OS lets you ask about another computer
    ranked = [(s, d) for s, d in rank(question, docs, hint) if s > 0]  # words like "mac" or "windows" in the question win over this host
    if want_json:
        print(json.dumps([{"id": d["id"], "score": round(s, 2)} for s, d in ranked[:max(top_n, 3)]]))
        return 0
    kind = next(k for k in KINDS if k[0] == subject(question))
    sure = bool(ranked) and ranked[0][0] >= SURE
    if sure:
        for _, best in ranked[:top_n]:
            print(f"Best match: {best['title']}  (guide: Guides/fix/{best['id']}.md)\n")
            if kind[0] == "computer" and best is ranked[0][1]:
                for t in tips(info): print("* " + t)
                print()
            i = best["text"].find("## Symptoms")
            print(best["text"][i:] if i >= 0 else best["text"])
        rest = [d for s, d in ranked[top_n:top_n + 3] if s >= SURE and s >= ranked[0][0] * 0.4]
        if rest: print("Also possibly: " + "; ".join(f"{d['title']} ({d['id']})" for d in rest))
    elif kind[2]:
        print(f"This sounds like {kind[2]}. Unbrick has no step-by-step guide for that problem." + (f"\n{kind[4]}{'' if kind[4].endswith('.') else '.'}" if kind[4] else ""))
    else:
        print("Not sure which problem that is. Try describing what you see, e.g. 'no wifi', 'blue screen', 'printer offline'.")
        if ranked: print("Closest guides: " + "; ".join(f"{d['title']} ({d['id']})" for _, d in ranked[:3]))
    print(f"\nThis computer: {info['os']} {info['version']}, {info.get('free_gb', '?')} GB free, up {info.get('uptime_days', '?')} days")
    tools = [(sc, d) for sc, d in rank(question, load_tools(), hint) if reachable(d, host)]
    if kind[3]:   # not a computer: only the tools made for that thing
        good = [(0, d) for i in kind[3] for _, d in tools if d["id"] == i and d["kind"] == "Unbrick"]
    else:
        other = {i for k in KINDS for i in k[3]} - {"projector", "phonebackups"}
        tools = [(sc, d) for sc, d in tools if d["id"] not in other]
        named = [i for i in re.findall(r"[a-z]+", ranked[0][1]["tool"])] if sure else []   # the guide's own tools come first
        good = [(0, d) for i in dict.fromkeys(named) for _, d in tools if d["id"] == i and d["kind"] == "Unbrick"]
        have = {d["id"] for _, d in good}
        top_s = tools[0][0] if tools else 0
        good = (good + [(sc, d) for sc, d in tools if d["id"] not in have and sc >= max(SURE, top_s * 0.55)])[:5]
    if good:
        print("\nTools for this:")
        for sc, d in good:
            if d["kind"] == "Unbrick":
                print(f"  * {d['title']}  (Unbrick: More tools > {d['title']})\n      {d['text'][:180]}")
            else:
                if d["os"] == "Mac": where = "Mac, " + ("already on the Mac" if d.get("builtin") else f"Tool shop: thirdparty.py fetch {d['id']}")
                elif d["os"] == "Linux": where = f"Linux: sudo apt install {d['apt']}" if d.get("apt") else "Linux"
                else: where = f"Windows, Tool shop: thirdparty.py fetch {d['id']}"
                if d.get("manual") and not d.get("builtin") and not d.get("apt"): where = f"{d['os']}, download from {d.get('page')}"
                print(f"  * {d['title']}  (third-party, {where})\n      {d['text'][:180]}")
                for h in d.get("how", [])[:2]: print(f"      - {h}")
    if use_ai:
        key = api_key()
        if not key:
            print("\n(No ANTHROPIC_API_KEY or ai-keys.conf found: staying offline.)")
        else:
            print("\nAsking Claude for a tailored answer (sends your question, the top guides and the OS/free-space summary)...\n")
            try:
                print(ask_claude(question, ranked[:3], info, key))
            except Exception as e:
                print(f"(Claude was not reachable: {e}. The offline answer above still applies.)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
