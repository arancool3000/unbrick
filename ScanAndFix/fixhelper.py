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

STOP = set("a an the my is it to of and or on in i me im i'm its it's this that with for be was are at can cant can't wont won't not no do does doesnt doesn't dont don't just keeps keep any some when what how why help please computer pc laptop isnt wasnt didnt has have had get gets got getting so very really all goes going been being from then than there here ive think thinks make".split()) - {"no", "not"}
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
            "windows": "Windows", "pc": "Windows", "win11": "Windows", "win10": "Windows", "dell": "Windows", "hp": "Windows", "lenovo": "Windows",
            "surface": "Windows", "acer": "Windows", "asus": "Windows", "cortana": "Windows",
            "linux": "Linux", "ubuntu": "Linux", "debian": "Linux", "fedora": "Linux", "raspberry": "Linux", "raspbian": "Linux", "pi": "Linux", "grub": "Linux"}

# What the question is about. A laptop guide is no use for a phone, so each guide about something else is only offered
# when that thing is what the question names first. (kind, words, what to call it, its Unbrick tools, more help)
APPLE_HELP = "Apple's own steps for every iPhone and iPad problem: support.apple.com"
CHARGE = "Try another cable and plug. Still nothing? Switch it off and gently clean the fluff out of its socket with a wooden toothpick."
KINDS = [
    ("iphone", r"iphones?|ipads?|ipods?|ios", "an iPhone or iPad", ("iosrestore", "phones", "phonebackups"), APPLE_HELP),
    ("android", r"androids?|galaxy|samsung(?! (?:tv|laptop|ssd|monitor|printer))|pixel|oneplus|xiaomi|redmi|huawei|motorola|moto g\d*|(?:smart|mobile )?phones?|mobile|tablet",
     "a phone or tablet", ("phonereviver", "bootloop", "phones", "phonebackups"),
     "If it's an iPhone, type iPhone in the question"),
    ("console", r"ps[345]|playstation|xbox|nintendo(?: switch)?|(?:my|the) switch|^switch (?:wont|isnt|is|keeps|stuck|doesnt|dock)|joy-?cons?", "a games console", ("consolerescue", "consoles"), "There is more in Guide/Consoles-and-TVs.md on the stick"),
    ("tv", r"tvs?|television|telly|roku|chromecast|fire ?stick", "a TV", ("tvrescue", "consoles", "projector"), "There is more in Guide/Consoles-and-TVs.md on the stick"),
    ("board", r"(?:smart|touch|interactive|white) ?-?(?:white)?boards?|interactive panel|promethean|activpanel|clevertouch", "a touch board", ("touchboard",), ""),
    ("kiosk", r"kiosks?|signage|menu boards?|self[- ]service", "a kiosk or public screen", ("kioskguard",), ""),
    ("chromebook", r"chromebooks?|chromeos|chrome os", "a Chromebook", ("chromebook",), "There is more in Guide/Chromebook.md on the stick"),
    ("kindle", r"kindles?|kobo|e-?readers?", "an e-reader", ("kindle",), ""),
    ("car", r"cars?|van|check[- ]engine|engine light|obd(?:-?ii|2)?", "a car", ("car",), "There is more in Guide/Cars.md on the stick"),
    ("3dprinter", r"3d ?-?print\w*|bambu|creality|ender|filament|nozzle|klipper", "a 3D printer", ("printer", "bambu"), "There is more in Guide/Printers.md and Guide/Bambu.md on the stick"),
    ("mcu", r"esp32\w*|esp8266|arduino|(?:raspberry pi )?pico|microcontroller|micro ?:?bit", "a microcontroller board", ("mcureviver",), ""),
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


def os_named(question):
    """The system the question names: that wins over the computer it is typed on."""
    return next((OS_WORDS[w] for w in re.findall(r"[a-z0-9]+", clean(question)) if w in OS_WORDS), None)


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
        meta = dict(re.findall(r"^(keywords|os|tool|next): (.*)$", text, re.M))
        title = text.splitlines()[0].lstrip("# ").strip()
        docs.append(index({"id": f[:-3], "title": title, "os": meta.get("os", "Both"), "tool": meta.get("tool", ""), "next": meta.get("next", ""), "text": text},
                          title + " , " + meta.get("keywords", ""), text))
    return docs


def load_tools():
    """Unbrick's own tools (the cards in gui.html) and the third-party tools (thirdparty.json), as searchable docs,
    so "I want to ..." finds the tool to use as well as the guide."""
    here = os.path.dirname(os.path.abspath(__file__)); out = {}
    try:
        with open(os.path.join(here, "gui.html"), encoding="utf-8", errors="replace") as fh: html_ = fh.read()
        for tid, name, desc, btn, only in re.findall(r"^\s*\[\s*'([a-z0-9_]+)'\s*,\s*'((?:[^'\\]|\\.)*)'\s*,\s*'((?:[^'\\]|\\.)*)'\s*,\s*\[\s*'([^']*)'[^\]]*\](?:\s*,\s*'(\w+)')?", html_, re.M):
            name, desc = name.replace("\\'", "'"), desc.replace("\\'", "'")
            if tid == "fixhelper": continue   # that's this
            out[tid] = index({"id": tid, "title": name, "os": "Both", "only": only, "press": btn, "kind": "Unbrick", "text": desc}, name, desc)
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


VAGUE = {stem(w) for w in "rescue doctor repair fix tool check disk drive".split()}   # half of Unbrick's tools have one of these in their name


def rank(query, docs, os_hint=None):
    q = toks(query); kind = subject(query); qp = pairs(query)
    exact = {stem(w) for w in q}
    near = {stem(w) for t in q for w in SYN.get(t, "").split()} - exact
    n = len(docs) or 1
    df = {}
    for d in docs:
        for w in d["bag"]:
            df[w] = df.get(w, 0) + 1
    dp = {p: sum(p in d["pairs"] for d in docs) for p in qp}
    want_os = os_named(query) or os_hint
    near_of = {stem(t): {stem(w) for w in SYN.get(t, "").split()} for t in q}
    rare = {stem(t): math.log(1 + n / df.get(stem(t), 0.5)) for t in q if t not in OS_WORDS}
    out = []
    for d in docs:
        s = 0.0
        for words, weight in ((exact, 1.0), (near, 0.6)):
            for w in words:
                if w in d["bag"]: s += weight * math.log(1 + n / df[w]) * (1.0 if w in d["head"] and not (d.get("kind") and w in VAGUE) else 0.6 if d.get("kind") and df[w] < 4 else 0.3)
        s += sum(2.0 * math.log(1 + n / dp[p]) / math.log(1 + n) for p in qp & d["pairs"])   # "not working" is in ten guides and says little
        s /= (1 + len(d["head"])) ** 0.15   # a long keyword list shouldn't win just by being long
        # one word in common isn't an answer ("dropped water on my laptop" is not "the Wi-Fi drops"): count what the guide leaves unexplained
        s *= 0.4 + 0.6 * sum(rare[w] for w in rare if w in d["bag"] or near_of.get(w, set()) & d["bag"]) / (sum(rare.values()) or 1)
        if want_os and d["os"] in ("Windows", "Mac", "Linux") and d["os"] != want_os:
            s *= 0.0 if want_os == "Linux" and d.get("kind") is None else 0.4   # Windows menus are no help on a Raspberry Pi
        if d.get("kind") is None and not ((exact | near) - {"not", "work", "stop"}) & d["head"]: s *= 0.4   # "wifi not working" isn't "printer not working"
        if want_os == "Linux" and d.get("only") in ("linux", "nix"): s *= 1.5   # made for it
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


SURE = 1.7    # below this the best guide is a guess


def reachable(d, host):
    """Is this Unbrick card shown on this computer? (gui.html hides the Windows-only and Linux-only ones elsewhere)"""
    return {"win": host == "Windows", "linux": host == "Linux", "nix": host != "Windows"}.get(d.get("only") or "", True)


def short(s, n=170):
    """The first sentence or two: whole ones, never cut off in the middle of a word."""
    out = ""
    for part in re.split(r"(?<=[.!?])\s+", s.strip()):
        if len(out) > 50 and len(out) + len(part) > n: break
        out = (out + " " + part).strip()
    return out if len(out) <= n * 1.6 else out[:n].rsplit(" ", 1)[0] + "..."


def show(d):
    """The guide in plain text, for a window that shows plain text: what to do first at the top, no # or ** marks."""
    parts = re.split(r"^## (.*)$", d["text"].replace("**", ""), flags=re.M)[1:]
    names = {"Quick checks": "First:", "Fixes (safest first)": "Then try these in order:", "Unbrick tool": "What Unbrick can do:"}
    for name, body in zip(parts[::2], parts[1::2]):
        body = body.strip("\n")
        if name == "Symptoms":
            print("For: " + "; ".join(l[2:].strip().rstrip(".") for l in body.splitlines() if l.startswith("- ")) + ".")
        else:
            name = "Get help if:" if re.search(r"\bpro(?:fessional)?\b", name) else names.get(name, name + ":")
            print("\n" + name + "\n" + body)


def use(d):
    return f"open More tools > {d['title']} and press {d['press']}."


def tool_list(good):
    for d in good:
        if d["kind"] == "Unbrick":
            print(f"* {d['title']}: {short(d['text'])}")
            continue
        if d["os"] == "Mac": where = "already on every Mac" if d.get("builtin") else "for Mac, in the Tool shop"
        elif d["os"] == "Linux": where = f"for Linux: sudo apt install {d['apt']}" if d.get("apt") else "for Linux"
        else: where = "for Windows, in the Tool shop"
        if d.get("manual") and not d.get("builtin") and not d.get("apt"): where = f"for {d['os']}, from {d.get('page')}"
        print(f"* {d['title']} (another maker's tool, {where}): {short(d['text'])}")


def ai_answer(question, ranked, info):
    """Claude's answer, or None after saying why there isn't one. Says what is sent before sending it."""
    key = api_key()
    if not key:
        print("Ask Claude needs your own key, in the file ai-keys.conf on the stick. This answer is from the stick instead.\n")
        return None
    print("Asking Claude. This sends your question, this computer's type and free space, and the closest guides to Anthropic.\n", flush=True)
    try: return ask_claude(question, ranked[:3], info, key) or None
    except Exception as e:
        why = "it refused the key in ai-keys.conf" if getattr(e, "code", 0) in (401, 403) else "it couldn't be reached"
        print(f"Claude didn't answer: {why}. This answer is from the stick instead.\n")
        return None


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
        print("The guides are missing from this stick. Open Settings > Check the stick and press Update to get them back.")
        return 1
    info = machine()
    host = {"Darwin": "Mac", "Windows": "Windows", "Linux": "Linux"}.get(info["os"], info["os"])
    named = os_named(question)
    hint = os.environ.get("FIX_OS") or (host if host in ("Mac", "Windows") else "Windows")   # FIX_OS: ask about another computer. There are no Linux
    # guides, and what starts from the stick is mostly a Windows PC, so Linux is shown the Windows guide, and told so
    ranked = [(s, d) for s, d in rank(question, docs, hint) if s > 0]
    if want_json:
        print(json.dumps([{"id": d["id"], "score": round(s, 2)} for s, d in ranked[:max(top_n, 3)]]))
        return 0
    kind = next(k for k in KINDS if k[0] == subject(question))
    best = ranked[0][1] if ranked and ranked[0][0] >= SURE else None

    # The tools: the ones the guide names, or without a guide the ones that fit the question. Another maker's tool only
    # when the question asks for it by name: matching on words offered a disk eraser for "low memory".
    tools = [(s, d) for s, d in rank(question, load_tools(), hint) if reachable(d, host)]
    own = {d["id"]: d for _, d in tools if d["kind"] == "Unbrick"}
    if best: good = [own[i] for i in dict.fromkeys(re.findall(r"[a-z]+", best["tool"])) if i in own]
    elif kind[3]: good = sorted((own[i] for i in kind[3] if i in own), key=lambda d: kind[0] != "3dprinter" or "bambu" in clean(question) and d["id"] != "bambu")
    else:
        other = {i for k in KINDS for i in k[3]} - {"projector"}
        good = [d for s, d in tools if d["kind"] == "Unbrick" and d["id"] not in other and s >= max(1.35, tools[0][0] * 0.55)][:3]
        good += [d for _, d in tools if d["kind"] != "Unbrick" and d["id"] in re.findall(r"[a-z0-9]+", clean(question))][:2]
    good = good[:3]

    answer = ai_answer(question, ranked, info) if use_ai else None
    if answer:
        print(answer.replace("**", "").strip())
        if best: print(f"\nThe stick's own guide for this: {best['title']}.")
        elif good: print("\nTools for this:"); tool_list(good)
    elif best:
        for _, d in ranked[:top_n]:
            print(f"Best match: {d['title']}")
            if d["os"] in ("Windows", "Mac") and d["os"] != host and not named and not os.environ.get("FIX_OS"):
                print({"Windows": "This guide is for Windows. Is it a Mac? Add the word Mac to your question.",
                       "Mac": "This guide is for a Mac."}[d["os"]] + (" On Linux, use the Unbrick tools at the end." if host == "Linux" else ""))
            if d is best and kind[0] == "computer" and d["os"] in ("Both", host):
                for t in tips(info): print("* " + t)
            show(d); print()
        rest = [d["title"] for s, d in ranked[top_n:top_n + 3] if s >= SURE and s >= ranked[0][0] * 0.4]
        if rest: print("Not that? It could be: " + "; ".join(rest) + ".")
    else:
        near = [d["title"] for s, d in ranked[:2] if s >= 1.2]
        charge = kind[0] in ("iphone", "android") and "charg" in clean(question)
        if kind[2]:
            print(f"This sounds like {kind[2]}. The stick has no step-by-step guide for that problem.")
            if charge: print(CHARGE); good = []
            if kind[4]: print(kind[4] + ".")
        elif good: print("The stick has no step-by-step guide for that.")
        else: print("Not sure which problem that is. Type what you see or hear, for example: no wifi, blue screen, printer offline.")
        if good: print("\nTools for this:"); tool_list(good); print()
        elif near and not kind[2]: print("The closest guides are: " + "; ".join(near) + ". Type one of those names to read it.")

    mine = [d for d in good if d["kind"] == "Unbrick"]
    if best and best["next"]: step = best["next"]
    elif not best and charge: step = "try another cable and plug."
    elif mine:
        there = best["os"] if best and best["os"] in ("Windows", "Mac") and best["os"] != host and (named or os.environ.get("FIX_OS")) else ""
        step = {"Windows": "on the Windows PC, ", "Mac": "on the Mac, "}.get(there, "") + use(mine[0])
    elif best: step = "do the first thing on the list above."
    elif good: step = f"open More tools > Tool shop, type {good[0]['id']} and press List."
    elif kind[2]: step = "try the advice above, or ask its maker."
    else: step = "open This computer and press Check only. It looks the whole computer over and changes nothing."
    print("Next step: " + step)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
