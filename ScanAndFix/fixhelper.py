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

STOP = set("a an the my is it to of and or on in i me im i'm its it's this that with for be was are at can cant can't wont won't not no do does doesnt doesn't dont don't just keeps keep any some when what how why help please computer pc laptop".split()) - {"no", "not"}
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
            "windows": "Windows", "win11": "Windows", "win10": "Windows", "dell": "Windows", "hp": "Windows", "lenovo": "Windows"}


def toks(s):
    return [w for w in re.findall(r"[a-z0-9][a-z0-9'\-]*", s.lower()) if w not in STOP]


def stem(w):
    for suf in ("ing", "ed", "es", "s"):
        if len(w) > 4 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def load():
    docs = []
    for f in sorted(os.listdir(GUIDES)) if os.path.isdir(GUIDES) else []:
        if not f.endswith(".md") or f.startswith("."):
            continue
        try: text = open(os.path.join(GUIDES, f), encoding="utf-8", errors="replace").read()
        except OSError: continue
        meta = dict(re.findall(r"^(keywords|os|tool): (.*)$", text, re.M))
        title = text.splitlines()[0].lstrip("# ").strip()
        # title and keywords count 3x; body once
        bag = [stem(w) for w in toks(title + " " + meta.get("keywords", "")) * 3 + toks(text)]
        docs.append({"id": f[:-3], "title": title, "os": meta.get("os", "Both"), "tool": meta.get("tool", ""), "text": text, "bag": bag})
    return docs


def load_tools():
    """Unbrick's own tools (the cards in gui.html) and the third-party tools (thirdparty.json), as searchable docs,
    so "I want to ..." finds the tool to use as well as the guide."""
    here = os.path.dirname(os.path.abspath(__file__)); out = []
    try:
        html_ = open(os.path.join(here, "gui.html"), encoding="utf-8", errors="replace").read()
        for tid, name, desc in re.findall(r"\[\s*'([a-z0-9_]+)'\s*,\s*'((?:[^'\\]|\\.)*)'\s*,\s*'((?:[^'\\]|\\.)*)'", html_):
            name, desc = name.replace("\\'", "'"), desc.replace("\\'", "'")
            out.append({"id": tid, "title": name, "os": "Both", "kind": "Unbrick", "text": desc,
                        "bag": [stem(w) for w in toks(name) * 3 + toks(desc)]})
    except OSError: pass
    for fname, os_ in (("thirdparty.json", "Windows"), ("thirdparty-mac.json", "Mac"), ("thirdparty-linux.json", "Linux")):
      try:
        for t in json.load(open(os.path.join(here, fname)))["tools"]:
            body = t.get("what", "") + " " + " ".join(t.get("how", []))
            out.append({"id": t["id"], "title": t["name"], "os": os_, "kind": "Third-party", "cat": t.get("cat", ""),
                        "text": body, "how": t.get("how", []), "pe": t.get("pe"), "manual": t.get("manual"), "page": t.get("page"),
                        "needs": t.get("needs"), "apt": t.get("apt"), "builtin": t.get("builtin"),
                        "bag": [stem(w) for w in toks(t["name"] + " " + t.get("cat", "")) * 3 + toks(body)]})
      except (OSError, ValueError, KeyError): pass
    return out


def rank(query, docs, os_hint=None):
    q = toks(query)
    expanded = q + [w for t in q for w in SYN.get(t, "").split()]
    qs = [stem(w) for w in expanded]
    bigrams = {" ".join(p) for p in zip(q, q[1:])}
    n = len(docs)
    df = {}
    for d in docs:
        for w in set(d["bag"]):
            df[w] = df.get(w, 0) + 1
    want_os = os_hint
    for t in q:
        if t in OS_WORDS:
            want_os = OS_WORDS[t]
    out = []
    for d in docs:
        tf = {}
        for w in d["bag"]:
            tf[w] = tf.get(w, 0) + 1
        norm = math.sqrt(len(d["bag"])) or 1
        s = sum((1 + math.log(tf[w])) * math.log(1 + n / df[w]) for w in set(qs) if w in tf) / norm * 10
        low = d["text"].lower()
        s += sum(1.5 for b in bigrams if b in low)
        if want_os and d["os"] not in ("Both", want_os):
            s *= 0.4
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
        t.append(f"This computer has only {info['free_gb']} GB ({info['free_pct']}%) free: low space alone causes slowness, failed updates and crashes. Run diskspace first.")
    if info.get("uptime_days", 0) > 7:
        t.append(f"It hasn't restarted for {info['uptime_days']} days: a restart fixes a lot. Do that first.")
    return t


def api_key():
    k = os.environ.get("ANTHROPIC_API_KEY")
    if k:
        return k
    conf = os.path.join(STICK, "ai-keys.conf")
    try:
        m = re.search(r"^\s*(?:export\s+)?ANTHROPIC_API_KEY=['\"]?([^'\"\s]+)", open(conf).read(), re.M)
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


def main(argv):
    use_ai = "--ai" in argv or os.environ.get("FIX_AI") == "1"
    want_json = "--json" in argv
    top_n = 1
    args = []
    it = iter(argv)
    for a in it:
        if a == "--top":
            top_n = int(next(it, "1"))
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
    hint = {"Darwin": "Mac", "Windows": "Windows"}.get(info["os"])
    hint = os.environ.get("FIX_OS") or hint  # FIX_OS lets you ask about another computer
    ranked = rank(question, docs, hint)  # words like "mac" or "windows" in the question win over this host
    if want_json:
        print(json.dumps([{"id": d["id"], "score": round(s, 2)} for s, d in ranked[:max(top_n, 3)]]))
        return 0
    best_s, best = ranked[0]
    if best_s < 1.0:
        print("Not sure which problem that is. Try describing what you see, e.g. 'no wifi', 'blue screen', 'printer offline'.\n")
    print(f"Best match: {best['title']}  (guide: Guides/fix/{best['id']}.md)\n")
    for t in tips(info):
        print("* " + t)
    print()
    i = best["text"].find("## Symptoms")
    print(best["text"][i:] if i >= 0 else best["text"])
    if len(ranked) > 1:
        print("Also possibly: " + "; ".join(f"{d['title']} ({d['id']})" for _, d in ranked[1:4]))
    print(f"\nThis computer: {info['os']} {info['version']}, {info.get('free_gb', '?')} GB free, up {info.get('uptime_days', '?')} days")
    tools = rank(question, load_tools(), hint)
    top_s = tools[0][0] if tools else 0
    good = [(sc, d) for sc, d in tools if sc >= max(1.0, top_s * 0.55)][:5]
    if good:
        print("\nTools for this:")
        for sc, d in good:
            if d["kind"] == "Unbrick":
                print(f"  * {d['title']}  (Unbrick: Start Unbrick > More > {d['title']})\n      {d['text'][:180]}")
            else:
                if d["os"] == "Mac": where = "Mac, " + ("already on the Mac" if d.get("builtin") else f"Tool shop: thirdparty.py fetch {d['id']}")
                elif d["os"] == "Linux": where = f"Linux: sudo apt install {d['apt']}" if d.get("apt") else "Linux"
                else: where = "Windows boot menu: T" + ("" if d.get("pe") else ", or run inside Windows")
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
