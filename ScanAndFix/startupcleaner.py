#!/usr/bin/env python3
"""Unbrick start-up cleaner: lists every program that starts with the computer and says what each one is.
Mac and Windows.
  Mac:     Login Items, your LaunchAgents (~/Library/LaunchAgents), system-wide LaunchAgents/Daemons (read-only)
  Windows: Run keys (this user and all users) and the Startup folders
Check lists only. Fix needs a name (STARTUP_NAME, typed in the GUI box): it switches off the ONE matching item of
yours (Mac: the LaunchAgent file is moved to a "disabled" folder; Windows: the Run entry is saved then removed).
"startupcleaner.py undo" puts every switched-off item back exactly as it was.
"""
import re, glob, shutil
import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # Windows' small Python does not look beside the script
from doctorkit import *
from slowpc import this_pc, PS_STARTUP

UNDO = "startupcleaner"
def undo_name(): return "-".join(filter(None, (UNDO, this_pc())))   # one record per computer: the stick moves between them
KNOWN = {"google": "Google updater (keeps Chrome up to date; safe to leave)", "adobe": "Adobe helper/updater (often safe to switch off)",
         "zoom": "Zoom", "spotify": "Spotify (safe to switch off)", "dropbox": "Dropbox sync", "onedrive": "OneDrive sync",
         "teams": "Microsoft Teams (safe to switch off)", "steam": "Steam (safe to switch off)", "discord": "Discord (safe to switch off)",
         "microsoft": "Microsoft helper/updater", "keystone": "Google updater",
         "securityhealth": "Windows Security icon (keep)", "realtek": "sound driver helper (keep)", "nvidia": "graphics driver helper",
         "epic": "Epic Games launcher (safe to switch off)", "skype": "Skype (safe to switch off)", "logitech": "Logitech device helper", "logioptions": "Logitech device helper", "logi.": "Logitech device helper"}
def what_is(name, kind=""):
    n = name.lower()
    if n.startswith("com.apple."): return "named like Apple's own, but Apple's don't start from here: run Scam check" if "yours" in kind else "part of macOS, going by its name"
    return next((v for k, v in KNOWN.items() if k in n), "unknown: look the name up before switching it off")

def mac_items():
    items = []
    say("  (If macOS asks about System Events: that is Unbrick reading the names of your login items.)")
    li = run(["osascript", "-e", 'tell application "System Events" to get the name of every login item'], 20)
    if not li: unchecked("macOS didn't let Unbrick read your login items: see System Settings > General > Login Items")
    for n in [x.strip() for x in li.split(",") if x.strip()]: items.append(("Login Item", n, None))
    for d, kind in ((os.path.join(HOME, "Library/LaunchAgents"), "yours"), ("/Library/LaunchAgents", "all users"), ("/Library/LaunchDaemons", "system")):
        for p in sorted(glob.glob(os.path.join(d, "*.plist"))):
            items.append((f"LaunchAgent ({kind})", os.path.basename(p)[:-6], p))
    return items

OFF = " (already off)"
def win_items():
    items = []
    for e in ps_json(PS_STARTUP):   # off: switched off in Task Manager, so it doesn't start
        items.append((f"Run key ({'yours' if e.get('Hive') == 'HKCU' else 'all users'})" + (OFF if e.get("Off") else ""), e.get("Name"), f"{e.get('Hive')}|{e.get('Cmd')}"))
    for kind, d in (("Startup folder", os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup")),
                    ("Startup folder (all users)", os.path.join(os.environ.get("ProgramData", ""), r"Microsoft\Windows\Start Menu\Programs\Startup"))):
        for p in glob.glob(os.path.join(d, "*")):
            if not p.endswith(".ini"): items.append((kind, os.path.basename(p), p))
    if not items: unchecked("Windows didn't list any start-up programs")
    return items

def raw_value(hive, name):
    """[value, type] of a Run entry exactly as stored: %ProgramFiles% stays %ProgramFiles%. None if it isn't there."""
    n = name.replace("'", "''")
    r = ps_json(f"$i=Get-Item '{hive}:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run' -EA 0; $r=if($i -and $i.Property -contains '{n}'){{ [pscustomobject]@{{V=[string]$i.GetValue('{n}','','DoNotExpandEnvironmentNames');K=[string]$i.GetValueKind('{n}')}} }}; $r")   # ($r: a pipe can't follow an if)
    return [r[0].get("V") or "", r[0].get("K") or "String"] if r else None

def switch_off(entry, act, gone):
    """Write the undo record first, then do it, then look: the record goes again if nothing changed."""
    undo = load_undo(undo_name()); save_undo(undo_name(), undo + [entry])
    try: act()
    except OSError: pass
    if gone(): return True
    save_undo(undo_name(), undo); say("  That didn't work, so nothing was changed. " + ("Switch it off in System Settings > General > Login Items." if OS == "Darwin" else "Switch it off in Task Manager > Startup.")); return False

def disable(target, items=None):
    items = items or (mac_items() if OS == "Darwin" else win_items())
    hits = [i for i in items if target.lower() == str(i[1]).lower()] or [i for i in items if target.lower() in str(i[1]).lower()]
    if len({str(h[1]).lower() for h in hits}) == 1: hits = ([h for h in hits if "(all users)" not in h[0] and "(system)" not in h[0]] or hits)[:1]   # one program, listed twice
    if len(hits) != 1:
        say(f"  Nothing in the list is called '{target}'. Check the spelling." if not hits else f"  {len(hits)} items match '{target}': {', '.join(str(h[1]) for h in hits[:5])}. Type the whole name of the one you mean."); return
    kind, name, ref = hits[0]; done = False
    if kind.endswith(OFF): say(f"  {name} is already switched off in Task Manager."); return
    if "(all users)" in kind or "(system)" in kind:
        say(f"  {name} belongs to all users/the system; switch it off in " + ("System Settings > General > Login Items & Extensions." if OS == "Darwin" else "Task Manager > Startup.")); return
    if OS == "Darwin":
        if kind == "LaunchAgent (yours)":
            dd = os.path.join(HOME, "Library/LaunchAgents (disabled by Unbrick)"); to = os.path.join(dd, os.path.basename(ref))
            def act(): os.makedirs(dd, exist_ok=True); own(dd); run(as_user(["launchctl", "unload", ref])); shutil.move(ref, to)
            if switch_off({"type": "mac-agent", "from": to, "to": ref}, act, lambda: not os.path.exists(ref)): fixed(f"switched off {name} (file moved to {dd})"); done = True
        else:
            q = name.replace("\\", "\\\\").replace('"', '\\"'); ask = lambda what: run(["osascript", "-e", f'tell application "System Events" to {what} login item "{q}"']).strip()
            path = ask("get the path of")
            if not path or path == "missing value": say(f"  macOS didn't say where {name} is, so Undo couldn't put it back. Nothing was changed: switch it off in System Settings > General > Login Items."); return
            hidden = ask("get the hidden of") == "true"
            if switch_off({"type": "mac-login", "name": name, "path": path, "hidden": hidden}, lambda: ask("delete"), lambda: not ask("get the path of")): fixed(f"removed login item {name}"); done = True
    elif kind.startswith("Run key"):
        hive = ref.split("|", 1)[0]; raw = raw_value(hive, name); n = name.replace("'", "''")
        if not raw: say(f"  Windows didn't let Unbrick read {name}, so nothing was changed. Use Task Manager > Startup."); return
        if switch_off({"type": "win-run", "hive": hive, "name": name, "value": raw[0], "regkind": raw[1]},
                      lambda: ps(f"Remove-ItemProperty '{hive}:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run' -Name '{n}'"), lambda: ps(f"(Get-Item '{hive}:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run').Property -contains '{n}'").strip() == "False"):
            fixed(f"switched off {name} (Run key {hive})"); done = True
    else:
        dd = os.path.join(os.path.dirname(os.path.dirname(ref)), "Startup (disabled by Unbrick)"); to = os.path.join(dd, name)
        def act(): os.makedirs(dd, exist_ok=True); shutil.move(ref, to)
        if switch_off({"type": "move", "from": to, "to": ref}, act, lambda: not os.path.exists(ref)): fixed(f"moved {name} out of the Startup folder"); done = True
    if done: say("  Undo puts it back. Restart the computer to feel the difference."); return name

def undo_all():
    un = undo_name(); un = un if load_undo(un) else UNDO; undo = load_undo(un); left = []   # UNDO: saved by older versions
    if not undo: say("Nothing to undo."); return 0
    for u in reversed(undo):
        t = u["type"]; name = u.get("name") or os.path.basename(u.get("to", "")); back = False
        try:
            if t in ("mac-agent", "move"):
                if os.path.exists(u["to"]): say(f"  {name} is already there again, so it was left alone"); continue
                os.makedirs(os.path.dirname(u["to"]), exist_ok=True); shutil.move(u["from"], u["to"]); back = True
                try: os.rmdir(os.path.dirname(u["from"]))   # Unbrick made this folder; it only goes when it's empty
                except OSError: pass
                if t == "mac-agent": run(as_user(["launchctl", "load", u["to"]]))
            elif t == "mac-login":
                q = lambda x: x.replace("\\", "\\\\").replace('"', '\\"')
                run(["osascript", "-e", f'tell application "System Events" to make login item at end with properties {{path:"{q(u["path"])}", hidden:{"true" if u.get("hidden") else "false"}}}'])
                back = bool(run(["osascript", "-e", f'tell application "System Events" to get the path of login item "{q(u["name"])}"']).strip())
            elif t == "win-run":
                v, n = u["value"].replace("'", "''"), u["name"].replace("'", "''")
                ps(f"New-ItemProperty '{u['hive']}:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run' -Name '{n}' -Value '{v}' -PropertyType {u.get('regkind', 'String')} -Force")
                back = (raw_value(u["hive"], u["name"]) or [None])[0] == u["value"]
        except OSError: pass
        if back: fixed(f"put back {name}")
        else: left.insert(0, u); say(f"  couldn't put back {name}")
    save_undo(un, left)
    say("")
    if left: say(f"Summary: {things(len(left))} couldn't be put back and {'is' if len(left) == 1 else 'are'} still in the undo list. Open Unbrick as administrator and press Undo again."); return 2
    say("Summary: done. Restart the computer and everything starts as it did before."); return 0

if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")   # a device name Windows can't print must not stop the tool
    if sys.argv[1:] == ["undo"]: say("Unbrick start-up cleaner: putting back what it switched off"); sys.exit(undo_all())
    header("start-up cleaner")
    if OS not in ("Darwin", "Windows"): say("On Linux, open Startup Applications (or Settings > Apps > Startup) to see and switch off what starts when you sign in."); sys.exit()
    say("[1/2] Programs that start with the computer")
    items = mac_items() if OS == "Darwin" else win_items()
    mine = [i for i in items if not i[0].endswith(OFF) and ("yours" in i[0] or i[0] in ("Login Item", "Startup folder"))]
    if mine: say("  Yours (Fix can switch these off):")
    for kind, name, _ in mine[:40]: say(f"    {name}: {what_is(name, kind)}")
    rest = [i for i in items if i not in mine]; fake = [n for k, n, _ in mine if "yours" in k and str(n).lower().startswith("com.apple.")]
    if rest: say("  Everyone's, or off already:")
    for kind, name, _ in rest[:40]: say(f"    {name}: {what_is(name, kind)}" + (OFF if kind.endswith(OFF) else ""))
    if len(rest) > 40: say(f"    and {len(rest) - 40} more")
    if OS == "Windows": say("  Apps from the Microsoft Store aren't in this list: see Task Manager > Startup.")
    say("[2/2] Switch one off")
    name = (os.environ.get("STARTUP_NAME") or "").strip(); gone = None
    if wants_fix() and name: gone = disable(name, items)
    say("")
    if gone: say(f"Summary: {gone} no longer starts with the computer.")
    elif wants_fix() and name: say("Summary: nothing was changed.")
    elif fake: say(f"Summary: {fake[0]} is named like Apple's own, but Apple's don't start from here. Run Scam check to see what it is.")
    elif len(mine) > 12: say(f"Summary: {len(mine)} programs start with your account, which is a lot. Type the name of one you don't need and press Fix.")
    elif UNCHECKED: finish()
    elif not mine: say("Summary: none of your own programs start with the computer, so there is nothing to switch off.")
    else: say(f"Summary: {things(len(mine)).replace('thing', 'program')} of yours start{'s' if len(mine) == 1 else ''} with the computer. That's a normal number. To switch one off, type its name and press Fix.")
