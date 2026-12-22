#!/usr/bin/env python3
"""Unbrick: extra virus fingerprints for the stick's scanner (ClamAV), on top of ClamAV's own.

  python3 extra-sigs.py [--stick DIR] [--offline]

1. Apple's XProtect rules (on a Mac): Apple's own malware rules, already on every Mac, in YARA form, which ClamAV
   reads directly. Copied as unbrick-xprotect.yara (no internet needed).
2. MalwareBazaar recent malware (abuse.ch, free): SHA-256 fingerprints of malware seen in the last 48 hours,
   written as a ClamAV hash list (unbrick-bazaar.hsb). Needs internet; skipped quietly without it.
Files go into Tools/clamav-db/, which every Unbrick scan already uses. Plain English only.
"""
import os, re, sys, time, urllib.request, shutil

def say(s): print(s, flush=True)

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
                tmp = os.path.join(db, ".unbrick-xprotect.tmp"); shutil.copyfile(p, tmp)      # half a rule file would break every scan
                os.replace(tmp, os.path.join(db, "unbrick-xprotect.yara")); added += 1
                say("  added Apple's own malware rules (XProtect)")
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
