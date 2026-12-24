#!/usr/bin/env python3
"""Unbrick: extra virus fingerprints for the stick's scanner (ClamAV), on top of ClamAV's own.

  python3 extra-sigs.py [--stick DIR] [--offline]

1. Apple's XProtect rules (on a Mac): Apple's own malware rules, already on every Mac, in YARA form. ClamAV reads most of
   that, so they are saved as unbrick-xprotect.yara, with the parts it can't read put another way (no internet needed).
2. MalwareBazaar recent malware (abuse.ch, free): SHA-256 fingerprints of malware seen in the last 48 hours,
   written as a ClamAV hash list (unbrick-bazaar.hsb). Needs internet; skipped quietly without it.
Files go into Tools/clamav-db/, which every Unbrick scan already uses. Plain English only.
"""
import os, re, sys, urllib.request

def say(s): print(s, flush=True)

def for_clamav(text):
    """Apple's rules in a form ClamAV can use: (rules, fingerprints, how many are usable, how many there are).
    ClamAV has no "hash" part, and one rule that uses it also stops the next rule from working. It also drops helper rules
    without text of their own ("Macho"), and every rule that leans on one then never matches. And it reads a 32-bit number
    from 0x80000000 up as a negative one, so those never match either: asked in two halves, they do."""
    total = len(re.findall(r"(?m)^\s*(?:(?:private|global)\s+)*rule\s+\w+", text))
    found = re.findall(r"(?ms)^((?:(?:private|global)\s+)*)rule\s+(\w+)(.*?)^\}", text)
    if not found or len(found) != total: return None               # written another way than we know
    helpers, rules, prints, left_out = {}, [], [], []; used = every = 0
    for kind, name, body in found:
        top, mark, cond = body.rpartition("condition:")
        cond = re.sub(r"//.*", "", cond)
        for h, c in helpers.items(): cond = re.sub(rf"\b{h}\b", lambda m: f"({c})", cond)
        whole = r'hash\.sha(?:1|256)\s*\(\s*0\s*,\s*filesize\s*\)\s*==\s*"([0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?)"'
        mine = [] if re.search(r"not\s*\(?\s*hash\.", cond) else re.findall(whole, cond)     # the fingerprint of a whole file: ClamAV has its own list for those
        cond = re.sub(whole, "false", cond) if mine else cond
        cond = re.sub(r"uint32\s*\(\s*(\d+)\s*\)\s*==\s*0x([89a-fA-F][0-9a-fA-F]{3})([0-9a-fA-F]{4})\b",
                      lambda m: f"(uint16({m[1]}) == 0x{m[3]} and uint16({int(m[1]) + 2}) == 0x{m[2]})", cond)
        text_in_it = re.search(r"(?m)^\s*strings:", top); private = "private" in kind
        if private and not text_in_it: helpers[name] = cond.strip(); continue
        every += not private; prints += [f"{h.lower()}:*:Unbrick.{name}:73" for h in mine]
        good = text_in_it and not re.search(r"\b(hash|pe|elf|macho|math|dotnet|magic|cuckoo|time)\.", cond) and not any(re.search(rf"\b{x}\b", cond) for x in left_out)
        if not good: left_out.append(name)
        if good: rules.append(f"{kind}rule {name}{top}{mark}{cond}}}\n")
        used += not private and bool(good or mine)
    return "\n".join(rules), "\n".join(sorted(set(prints))) + "\n" * bool(prints), used, every

def put(path, text):
    tmp = path + ".tmp"      # half a rule file could spoil every scan
    with open(tmp, "w", encoding="utf-8") as f: f.write(text)
    os.replace(tmp, path)

def main(argv):
    stick = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if "--stick" in argv: stick = argv[argv.index("--stick") + 1]
    db = os.path.join(stick, "Tools", "clamav-db")
    try: os.makedirs(db, exist_ok=True)
    except OSError: say("  extra virus fingerprints: the stick can't be written to, so they were skipped"); return 1
    added = 0
    # 1. Apple XProtect (YARA)
    for p in ("/Library/Apple/System/Library/CoreServices/XProtect.bundle/Contents/Resources/XProtect.yara",
              "/System/Library/CoreServices/XProtect.bundle/Contents/Resources/XProtect.yara"):
        if os.path.isfile(p):
            try:
                with open(p, encoding="utf-8", errors="replace") as f: text = f.read()
                got = for_clamav(text); yara = os.path.join(db, "unbrick-xprotect.yara")
                put(yara, got[0] if got else text)
                if got and got[1]: put(os.path.join(db, "unbrick-xprotect.hsb"), got[1])
                added += 1
                say(f"  added Apple's own malware rules (XProtect; {got[2]} of {got[3]} work in this scanner)" if got else "  added Apple's own malware rules (XProtect; some may not work in this scanner)")
            except OSError: pass
            break
    # 2. MalwareBazaar: recent malware hashes
    if "--offline" not in argv:
        key = os.environ.get("ABUSECH_AUTH_KEY") or ""
        kf = os.path.join(stick, "abusech-key.txt")
        if not key and os.path.isfile(kf): key = open(kf).read().strip()
        try:
            if not key: raise RuntimeError("no key")
            import urllib.parse, json
            req = urllib.request.Request("https://mb-api.abuse.ch/api/v1/", headers={"User-Agent": "Unbrick", "Auth-Key": key},
                                         data=urllib.parse.urlencode({"query": "get_recent", "selector": "100"}).encode())
            data = json.loads(urllib.request.urlopen(req, timeout=30).read(8_000_000).decode("utf-8", "ignore")).get("data") or []
            old = os.path.join(db, "unbrick-bazaar.hsb")   # keep earlier ones too: the list grows every time the stick prepares
            prev = [l.split(":")[0] for l in open(old)] if os.path.isfile(old) else []
            text = " ".join([d.get("sha256_hash", "") for d in data if isinstance(d, dict)] + prev)
            hashes = sorted(set(h.lower() for h in re.findall(r"\b[0-9a-fA-F]{64}\b", text)))
            if hashes:
                tmp = os.path.join(db, ".unbrick-bazaar.tmp")
                with open(tmp, "w") as f:
                    for h in hashes: f.write(f"{h}:*:Unbrick.MalwareBazaar.{h[:12]}:73\n")
                os.replace(tmp, os.path.join(db, "unbrick-bazaar.hsb")); added += 1
                say(f"  added {len(hashes)} fingerprints of recent malware (MalwareBazaar; the list grows each time)")
        except Exception:
            say("  recent-malware fingerprints: skipped (needs internet and a free abuse.ch key in abusech-key.txt on the stick)")
    return 0 if added else 1

if __name__ == "__main__":
    try: sys.exit(main(sys.argv[1:]))
    except Exception: say("  extra virus fingerprints: skipped (something unexpected happened)"); sys.exit(1)
