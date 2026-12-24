#!/usr/bin/env python3
"""Unbrick browser reset helper: pop-ups, a strange search engine or homepage, unwanted toolbars.
Chrome, Edge, Brave, Firefox and Safari, on Mac and Windows. Read-only: lists the extensions, homepage and search
engine of every profile, flags likely hijacks, and gives the exact reset steps for each browser.
"""
import re, glob, sys, os, json
import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # Windows' small Python does not look beside the script
from doctorkit import *
HOME = os.environ.get("UNBRICK_HOME") or HOME   # as admin, "~" can be somebody else's

GOOD_SEARCH = ("google", "bing", "duckduckgo", "ecosia", "yahoo", "brave", "startpage", "qwant", "yandex", "baidu", "naver")
BAD = re.compile(r"searchmine|search-?baron|mysearch|(?<!force)safesearch\.|searchmarquis|yessearch|conduit|babylon|delta-?search|"
                 r"(?<![a-z0-9-])ask\.com|webcrawler|snap\.do|chromesearch|searchbar|weknow|nationzoom|search\.(?:app(?!le)|tab|hr)|tabsearch|pdfconverter|"
                 r"websearches|qvo6|delta-homes|sweet-page|omiga-plus|istartsurf|trovi\.com|trovigo|mystartsearch|awesomehp|hohosearch|oursurfing|safefinder|searchpulse|hspart=|fr=yhs", re.I)
SEEN = []       # browsers found on this computer
HIJACKED = []   # browsers with something wrong
def bad(browser, what, todo): HIJACKED.append(browser); problem(what, todo)

def load(path):
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as f: d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError): return {}


def chromium_roots():
    if OS == "Darwin":
        b = os.path.join(HOME, "Library/Application Support")
        return {"Chrome": f"{b}/Google/Chrome", "Edge": f"{b}/Microsoft Edge", "Brave": f"{b}/BraveSoftware/Brave-Browser"}
    l = os.path.join(os.environ["UNBRICK_HOME"], r"AppData\Local") if os.environ.get("UNBRICK_HOME") else os.environ.get("LOCALAPPDATA", "")
    return {"Chrome": rf"{l}\Google\Chrome\User Data", "Edge": rf"{l}\Microsoft\Edge\User Data", "Brave": rf"{l}\BraveSoftware\Brave-Browser\User Data"}

def ext_name(prof, eid, e):
    """The name people see. Newer Chrome leaves it out of its settings file, and many names are stored per language."""
    m = e.get("manifest") or {}; d = str(e.get("path") or "")
    if d and not os.path.isabs(d): d = os.path.join(prof, "Extensions", *re.split(r"[\\/]", d))
    if not m.get("name") and d: m = load(os.path.join(d, "manifest.json"))
    n = str(m.get("name") or ""); k = re.fullmatch(r"__MSG_(\w+)__", n)
    if k:
        t = load(os.path.join(d, "_locales", str(m.get("default_locale") or "en"), "messages.json")) if d else {}
        n = next((str(v.get("message")) for x, v in t.items() if x.lower() == k.group(1).lower() and isinstance(v, dict)), "") or f"name not readable, id {eid}"
    return n

def check_chromium(browser, root):
    for prof in sorted(glob.glob(os.path.join(glob.escape(root), "*", "Preferences"))):
        prof = os.path.dirname(prof); pname = os.path.basename(prof); SEEN.append(browser)
        p = load(os.path.join(prof, "Preferences")); sec = load(os.path.join(prof, "Secure Preferences"))
        say(f"  {browser} / {pname}")
        if not p: say("    (could not read; close the browser and run again)"); continue
        def pick(*keys):   # on Windows and Mac the settings hijackers go for are kept in the second file
            for d in (sec, p):
                for k in keys: d = d.get(k) if isinstance(d, dict) else None
                if d: return d
        home = str(pick("homepage") or ""); startup = pick("session", "startup_urls") or []; dse = pick("default_search_provider_data", "template_url_data") or {}
        startup = [str(u) for u in startup] if isinstance(startup, list) else []; surl = str(dse.get("url") or "")
        say(f"    Homepage: {home[:80] or 'default'}; opens with: {', '.join(u[:80] for u in startup[:5]) or 'default'}{' and more' if len(startup) > 5 else ''}")
        say(f"    Search engine: {dse.get('short_name') or 'default (Google/Bing)'} {surl[:80]}")
        for u in dict.fromkeys([home, surl] + startup):
            if BAD.search(u): bad(browser, f"{browser} ({pname}) uses a known hijacker address: {u[:80]}", f"reset {browser} (steps below).")
        if surl and not BAD.search(surl) and not any(g in surl.lower() for g in GOOD_SEARCH): say("    Not one of the big search engines. Fine if you, your work or school chose it; if not, change it in Settings > Search engine.")
        exts = {**((p.get("extensions") or {}).get("settings") or {}), **((sec.get("extensions") or {}).get("settings") or {})}; mine, other = [], []
        for eid, e in exts.items():
            if not isinstance(e, dict) or e.get("location") in (5, 10): continue   # parts of the browser itself
            n = ext_name(prof, eid, e); loc = e.get("location"); off = " (off)" if e.get("state") == 0 or e.get("disable_reasons") else ""
            if not n: continue
            if BAD.search(n): bad(browser, f"{browser} extension '{n[:40]}' has the name of a known hijacker", "remove it at chrome://extensions (edge://extensions) unless you know it.")
            if loc in (2, 3, 4, 6, 7, 9): other.append(f"{n[:50]} [{ {4: 'from a folder', 7: 'set by a policy', 9: 'set by a policy'}.get(loc, 'added by another program')}]{off}")
            else: mine.append(n[:50] + off)
        if mine: say(f"    {len(mine)} extension(s) from the store: {', '.join(sorted(mine)[:15])}{' and more' if len(mine) > 15 else ''}")
        for n in sorted(other)[:15]: say(f"    Extension you may not have added yourself: {n}")
        if other: say("      (Password managers, antivirus and workplaces do this too. If you don't know one, remove it.)")
    if OS == "Darwin" and browser == "Chrome" and any("ExtensionInstallForcelist" in run(["defaults", "read", d]) for d in ("/Library/Managed Preferences/com.google.Chrome", os.path.join(HOME, "Library/Preferences/com.google.Chrome"))):
        say("    A policy adds extensions to Chrome. Normal for work, school or parental controls; if it is none of those, run 'Scam and spying check'.")

def check_firefox():
    root = os.path.join(HOME, "Library/Application Support/Firefox/Profiles") if OS == "Darwin" else \
        os.path.join(os.environ.get("UNBRICK_HOME") or "", r"AppData\Roaming\Mozilla\Firefox\Profiles") if os.environ.get("UNBRICK_HOME") else os.path.join(os.environ.get("APPDATA", ""), r"Mozilla\Firefox\Profiles")
    for prof in sorted(glob.glob(os.path.join(glob.escape(root), "*"))):
        try: prefs = open(os.path.join(prof, "prefs.js"), encoding="utf-8", errors="replace").read()
        except OSError: continue   # an empty profile
        SEEN.append("Firefox"); say(f"  Firefox / {os.path.basename(prof)}")
        h = re.search(r'"browser\.startup\.homepage",\s*"([^"]*)"', prefs); say(f"    Homepage: {h.group(1)[:80] if h else 'default'}")
        if h and BAD.search(h.group(1)): bad("Firefox", f"Firefox homepage is a known hijacker: {h.group(1)[:80]}", "refresh Firefox (steps below).")
        for a in load(os.path.join(prof, "extensions.json")).get("addons") or []:
            loc = str(a.get("location") or "")
            if a.get("type") not in (None, "extension") or loc.startswith(("app-builtin", "app-system")) and loc != "app-system-share": continue   # themes, languages and Firefox's own parts
            n = str((a.get("defaultLocale") or {}).get("name") or a.get("id"))[:50]; say(f"    Add-on: {n}{'' if loc == 'app-profile' else ' [added by another program]'}{'' if a.get('active') else ' (off)'}")
            if BAD.search(n): bad("Firefox", f"Firefox add-on '{n}' has the name of a known hijacker", "remove it in Firefox > Add-ons and themes.")

def check_safari():
    SEEN.append("Safari"); say("  Safari"); h = ""
    for d in ("Library/Containers/com.apple.Safari/Data/Library/Preferences/com.apple.Safari", "Library/Preferences/com.apple.Safari"): h = h or run(["defaults", "read", os.path.join(HOME, d), "HomePage"]).strip()
    say(f"    Homepage: {h[:80] or 'not readable from here; look in Safari > Settings > General'}")
    if h and BAD.search(h): bad("Safari", f"Safari homepage is a known hijacker: {h[:80]}", "change it back (steps below).")
    say("    Extensions: Safari > Settings > Extensions (they are apps; remove the app to remove the extension).")
    if "attribute:" in run(["profiles", "list"]): say("    This Mac has configuration profiles, which can force browser settings. 'Scam and spying check' looks at those.")

RESET = {"Chrome": "Settings > Reset settings > Restore settings to their original defaults (chrome://settings/reset)",
         "Edge": "Settings > Reset settings > Restore settings to their default values (edge://settings/reset)",
         "Brave": "Settings > Reset settings (brave://settings/reset)",
         "Firefox": "Help > More troubleshooting information > Refresh Firefox",
         "Safari": "Settings > General (homepage), Search (engine) and Extensions (turn off). If pop-ups go on: Settings > Privacy > Manage Website Data"}

if __name__ == "__main__":
    try: sys.stdout.reconfigure(errors="replace")
    except Exception: pass
    say("Unbrick browser reset helper (it only looks; nothing is changed)")
    if OS not in ("Darwin", "Windows"): say("Result: this check is for Mac and Windows. On Linux, use 'Everyday fixes', or your browser's Settings > Reset settings."); sys.exit()
    say("[1/2] Looking at your browsers")
    for b, r in chromium_roots().items():
        if os.path.isdir(r):
            try: check_chromium(b, r)
            except Exception: say(f"    ({b}: one profile has settings this check doesn't know, so {b} was not fully checked)")
    try: check_firefox()
    except Exception: say("    (Firefox was not fully checked)")
    if OS == "Darwin": check_safari()
    show = [b for b in RESET if b in (HIJACKED or SEEN)]
    if show: say("[2/2] How to reset" + (" the ones with a problem" if HIJACKED else ", if something still looks wrong"))
    if any(b != "Safari" for b in show): say("  This keeps bookmarks and passwords, but turns extensions off and signs you out of websites.")
    for b in show: say(f"  {b}: {RESET[b]}")
    say("")
    if HIJACKED: say(f"Result: {len(PROBLEMS)} sign{'s' * (len(PROBLEMS) > 1)} of a hijacked browser. Next: reset {' and '.join(show)} with the steps above. If it comes back, run 'Scam and spying check'.")
    elif not SEEN: say("Result: no browser settings were found for this person, so nothing was checked.")
    else: say("Result: no known hijacker was found. If you still get pop-ups, first switch off website notifications in the browser's settings: most come from there.")
