#!/usr/bin/env python3
"""Unbrick start-up cleaner: lists every program that starts with the computer and says what each one is.
Mac and Windows.
  Mac:     Login Items, your LaunchAgents (~/Library/LaunchAgents), system-wide LaunchAgents/Daemons (read-only)
  Windows: Run keys (this user and all users) and the Startup folders
Check lists only. Fix needs a name (STARTUP_NAME, typed in the GUI box): it switches off the ONE matching item of
yours (Mac: the LaunchAgent file is moved to a "disabled" folder; Windows: the Run entry is saved then removed).
"startupcleaner.py undo" puts every switched-off item back exactly as it was.
"""
import re, glob, shutil, plistlib
from doctorkit import *
from slowpc import this_pc

UNDO = "startupcleaner"
def undo_name(): return "-".join(filter(None, (UNDO, this_pc())))   # one record per computer: the stick moves between them
KNOWN = {"google": "Google updater (keeps Chrome up to date; safe to leave)", "adobe": "Adobe helper/updater (often safe to switch off)",
         "zoom": "Zoom", "spotify": "Spotify (safe to switch off)", "dropbox": "Dropbox sync", "onedrive": "OneDrive sync",
         "teams": "Microsoft Teams (safe to switch off)", "steam": "Steam (safe to switch off)", "discord": "Discord (safe to switch off)",
         "microsoft": "Microsoft helper/updater", "apple": "part of macOS/Apple", "keystone": "Google updater",
         "securityhealth": "Windows Security icon (keep)", "realtek": "sound driver helper (keep)", "nvidia": "graphics driver helper",
         "epic": "Epic Games launcher (safe to switch off)", "skype": "Skype (safe to switch off)", "logi": "Logitech device helper"}
def what_is(name):
    n = name.lower()
    for k, v in KNOWN.items():
        if k in n: return v
    return "unknown: search the name online before switching it off"

def mac_items():
    items = []
    li = run(["osascript", "-e", 'tell application "System Events" to get the name of every login item'], 20)
    if not li: say("  (macOS didn't let Unbrick read the login items: see System Settings > General > Login Items)")
    for n in [x.strip() for x in li.split(",") if x.strip()]: items.append(("Login Item", n, None))
    for d, kind in ((os.path.join(HOME, "Library/LaunchAgents"), "yours"), ("/Library/LaunchAgents", "all users"), ("/Library/LaunchDaemons", "system")):
        for p in sorted(glob.glob(os.path.join(d, "*.plist"))):
            items.append((f"LaunchAgent ({kind})", os.path.basename(p)[:-6], p))
    return items

def win_items():
    items = []
    for hive, kind in (("HKCU", "yours"), ("HKLM", "all users")):
        for e in ps_json(f"$k='{hive}:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run'; (Get-Item $k -EA 0).Property | % {{ [pscustomobject]@{{N=$_;V=(Get-ItemProperty $k).$_}} }}"):
            items.append((f"Run key ({kind})", e.get("N"), f"{hive}|{e.get('V')}"))
    for kind, d in (("Startup folder", os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup")),
                    ("Startup folder (all users)", os.path.join(os.environ.get("ProgramData", ""), r"Microsoft\Windows\Start Menu\Programs\Startup"))):
        for p in glob.glob(os.path.join(d, "*")):
            if not p.endswith(".ini"): items.append((kind, os.path.basename(p), p))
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
    save_undo(undo_name(), undo); say("  That didn't work, so nothing was changed. It may need admin rights, or permission (Mac: System Settings > Privacy & Security > Automation)."); return False

def disable(target):
    items = (mac_items() if OS == "Darwin" else win_items())
    hits = [i for i in items if target.lower() == str(i[1]).lower()] or [i for i in items if target.lower() in str(i[1]).lower()]
    if len(hits) != 1:
        say(f"  {len(hits)} items match '{target}'. Type a more exact name from the list (exactly one must match)."); return
    kind, name, ref = hits[0]; done = False
    if "(all users)" in kind or "(system)" in kind:
        say(f"  {name} belongs to all users/the system; switch it off in " + ("System Settings > General > Login Items & Extensions." if OS == "Darwin" else "Task Manager > Startup.")); return
    if OS == "Darwin":
        if kind == "LaunchAgent (yours)":
            dd = os.path.join(HOME, "Library/LaunchAgents (disabled by Unbrick)"); to = os.path.join(dd, os.path.basename(ref))
            def act(): os.makedirs(dd, exist_ok=True); run(["launchctl", "unload", ref]); shutil.move(ref, to)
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
    if done: say("  Undo puts it back. Restart the computer to feel the difference.")

def undo_all():
    un = undo_name(); un = un if load_undo(un) else UNDO; undo = load_undo(un); left = []   # UNDO: saved by older versions
    if not undo: say("Nothing to undo."); return 0
    for u in reversed(undo):
        t = u["type"]; name = u.get("name") or os.path.basename(u.get("to", "")); back = False
        try:
            if t in ("mac-agent", "move"):
                if os.path.exists(u["to"]): say(f"  {name} is already there again, so it was left alone"); continue
                os.makedirs(os.path.dirname(u["to"]), exist_ok=True); shutil.move(u["from"], u["to"]); back = True
                if t == "mac-agent": run(["launchctl", "load", u["to"]])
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
    if left: say(f"  {len(left)} item(s) couldn't be put back; they're still in the undo list. Open Unbrick as administrator and press Undo again."); return 2
    return 0

if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")   # a device name Windows can't print must not stop the tool
    if sys.argv[1:] == ["undo"]: header("start-up cleaner (undo)"); sys.exit(undo_all())
    header("start-up cleaner")
    if OS not in ("Darwin", "Windows"): say("Linux: run  systemctl --user list-unit-files --state=enabled  and look in ~/.config/autostart."); sys.exit()
    say("[1/2] Programs that start with the computer")
    how("we read the places the system starts programs from; nothing is changed.")
    items = mac_items() if OS == "Darwin" else win_items()
    for kind, name, _ in items: say(f"  {name}  [{kind}]  - {what_is(name)}")
    mine = [i for i in items if "yours" in i[0] or i[0] in ("Login Item", "Startup folder")]
    say(f"  {len(items)} items, {len(mine)} of them yours (the ones Fix can switch off).")
    if len(mine) > 12: problem(f"{len(mine)} programs start with your account", "switch off the ones you do not need: type a name and press Fix.")
    say("[2/2] Switch one off")
    name = (os.environ.get("STARTUP_NAME") or "").strip()
    if wants_fix() and name: disable(name)
    else: say("  To switch one off, type part of its name in the box and press Fix. Only one item is changed, with undo.")
    summary()
