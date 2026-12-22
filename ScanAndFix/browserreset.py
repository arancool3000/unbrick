#!/usr/bin/env python3
"""Unbrick browser reset helper: pop-ups, a strange search engine or homepage, unwanted toolbars.
Chrome, Edge, Brave, Firefox and Safari, on Mac and Windows. Read-only: lists the extensions, homepage and search
engine of every profile, flags likely hijacks, and gives the exact reset steps for each browser.
"""
import re, glob, sys, os, json
from doctorkit import *

GOOD_SEARCH = ("google", "bing", "duckduckgo", "ecosia", "yahoo", "brave", "startpage", "qwant", "yandex", "baidu", "naver")
BAD = re.compile(r"searchmine|search-?baron|mysearch|safesearch\.|searchmarquis|yessearch|conduit|babylon|delta-?search|"
                 r"(?<![a-z0-9-])ask\.com|webcrawler|snap\.do|chromesearch|searchbar|weknow|nationzoom|search\.(?:app|tab|hr)|tabsearch|pdfconverter", re.I)

def chromium_roots():
    if OS == "Darwin":
        b = os.path.join(HOME, "Library/Application Support")
        return {"Chrome": f"{b}/Google/Chrome", "Edge": f"{b}/Microsoft Edge", "Brave": f"{b}/BraveSoftware/Brave-Browser"}
    l = os.environ.get("LOCALAPPDATA", "")
    return {"Chrome": rf"{l}\Google\Chrome\User Data", "Edge": rf"{l}\Microsoft\Edge\User Data", "Brave": rf"{l}\BraveSoftware\Brave-Browser\User Data"}

def check_chromium(browser, root):
    for prof in sorted(glob.glob(os.path.join(root, "*", "Preferences"))):
        pname = os.path.basename(os.path.dirname(prof)); say(f"  {browser} / {pname}")
        try: p = json.load(open(prof, encoding="utf-8", errors="replace"))
        except Exception: say("    (could not read; close the browser and run again)"); continue
        sec = {}
        try: sec = json.load(open(os.path.join(os.path.dirname(prof), "Secure Preferences"), encoding="utf-8", errors="replace"))
        except Exception: pass
        home = p.get("homepage") or ""; startup = (p.get("session") or {}).get("startup_urls") or []
        dse = (p.get("default_search_provider_data") or {}).get("template_url_data") or {}
        surl = dse.get("url") or ""
        say(f"    Homepage: {home or 'default'}; opens with: {', '.join(str(u)[:80] for u in startup[:10]) or 'default'}")
        say(f"    Search engine: {dse.get('short_name') or 'default (Google/Bing)'} {surl[:80]}")
        for u in [home, surl] + list(startup):
            if u and BAD.search(u): problem(f"{browser} ({pname}) uses a known hijacker address: {u[:80]}", f"reset {browser}'s settings (steps below).")
        if surl and not any(g in surl.lower() for g in GOOD_SEARCH): say(f"    Not one of the big search engines. Fine if you, your work or school chose it; if not, change it in Settings > Search engine.")
        exts = {**((p.get("extensions") or {}).get("settings") or {}), **((sec.get("extensions") or {}).get("settings") or {})}
        for eid, e in exts.items():
            m = e.get("manifest") or {}; n = m.get("name", "")
            if not n or n.startswith("__MSG") and e.get("location") in (5, 10): continue
            if e.get("location") == 5: continue   # built-in component
            src = {1: "Web Store", 4: "unpacked folder", 3: "added by another program", 2: "added by another program", 6: "added by another program", 7: "set by a policy", 9: "set by a policy", 10: "built in"}.get(e.get("location"), "other")
            say(f"    Extension: {n[:50]}  [{src}]{'  (off)' if e.get('state') == 0 else ''}")
            if BAD.search(n): problem(f"{browser} extension '{n[:40]}' has the name of a known hijacker", "remove it at chrome://extensions (edge://extensions) unless you know it.")
            elif e.get("location") in (2, 3, 4, 6) and e.get("state") != 0: say("      (didn't come from you clicking Add in the store. Password managers and antivirus do this too; if you don't know it, remove it.)")
    pol = run(["defaults", "read", "com.google.Chrome"]) if OS == "Darwin" and browser == "Chrome" else ""
    if "ExtensionInstallForcelist" in pol: say("    A policy adds extensions to Chrome. Normal for work, school or parental controls; if it is none of those, look in System Settings > Privacy & Security > Profiles.")

def check_firefox():
    root = os.path.join(HOME, "Library/Application Support/Firefox/Profiles") if OS == "Darwin" else os.path.join(os.environ.get("APPDATA", ""), r"Mozilla\Firefox\Profiles")
    for prof in sorted(glob.glob(os.path.join(root, "*"))):
        say(f"  Firefox / {os.path.basename(prof)}")
        try: prefs = open(os.path.join(prof, "prefs.js"), errors="replace").read()
        except OSError: continue
        h = re.search(r'"browser\.startup\.homepage",\s*"([^"]*)"', prefs); say(f"    Homepage: {h.group(1)[:80] if h else 'default'}")
        if h and BAD.search(h.group(1)): problem(f"Firefox homepage is a known hijacker: {h.group(1)[:80]}", "Refresh Firefox (steps below).")
        try:
            for a in json.load(open(os.path.join(prof, "extensions.json"))).get("addons", []):
                if a.get("location") == "app-profile": say(f"    Add-on: {(a.get('defaultLocale') or {}).get('name', a.get('id'))[:50]}{'  (off)' if not a.get('active') else ''}")
        except Exception: pass

def check_safari():
    say("  Safari")
    h = run(["defaults", "read", "com.apple.Safari", "HomePage"]).strip(); say(f"    Homepage: {h or 'default (or not readable without Full Disk Access)'}")
    if h and BAD.search(h): problem(f"Safari homepage is a known hijacker: {h}", "Safari > Settings > General: set Homepage back.")
    say("    Extensions: Safari > Settings > Extensions (they are apps; remove the app to remove the extension).")
    if run(["profiles", "list"]).strip().lower().count("attribute") : say("    Configuration profiles are installed: check System Settings > Privacy & Security > Profiles for any you did not add.")

if __name__ == "__main__":
    try: sys.stdout.reconfigure(errors="replace")
    except Exception: pass
    header("browser reset helper (read-only)")
    if OS not in ("Darwin", "Windows"): say("Linux: open each browser's settings > Reset settings."); sys.exit()
    say("[1/2] Browsers, homepages, search engines and extensions")
    how("we read each browser profile's settings files; nothing is changed.")
    for b, r in chromium_roots().items():
        if os.path.isdir(r):
            try: check_chromium(b, r)
            except Exception: say(f"    ({b}: one profile has unexpected settings, so {b} was not fully checked)")
    try: check_firefox()
    except Exception: say("    (Firefox was not fully checked)")
    if OS == "Darwin": check_safari()
    say("[2/2] How to reset (keeps bookmarks and passwords; turns extensions off and signs you out of websites)")
    say("  Chrome: Settings > Reset settings > Restore settings to their original defaults (chrome://settings/reset)")
    say("  Edge:   Settings > Reset settings (edge://settings/reset)")
    say("  Firefox: Help > More troubleshooting information > Refresh Firefox")
    say("  Safari: Settings > General (homepage), Search (engine), Extensions (turn off), then Settings > Privacy > Manage Website Data if pop-ups persist")
    say("  If the hijack comes back after a reset, run Scam and spying check: it shows programs and policies that could be putting it back.")
    summary()
