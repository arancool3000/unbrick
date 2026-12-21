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

UNDO = "startupcleaner"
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
    li = run(["osascript", "-e", 'tell application "System Events" to get the name of every login item'], 20).strip()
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
    for d in (os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup"),
              os.path.join(os.environ.get("ProgramData", ""), r"Microsoft\Windows\Start Menu\Programs\Startup")):
        for p in glob.glob(os.path.join(d, "*")):
            if not p.endswith(".ini"): items.append(("Startup folder", os.path.basename(p), p))
    return items

def disable(target):
    items = (mac_items() if OS == "Darwin" else win_items())
    hits = [i for i in items if target.lower() in str(i[1]).lower()]
    if len(hits) != 1:
        say(f"  {len(hits)} items match '{target}'. Type a more exact name from the list (exactly one must match)."); return
    kind, name, ref = hits[0]; undo = load_undo(UNDO)
    if OS == "Darwin":
        if kind == "LaunchAgent (yours)":
            dd = os.path.join(HOME, "Library/LaunchAgents (disabled by Unbrick)"); os.makedirs(dd, exist_ok=True)
            run(["launchctl", "unload", ref]); shutil.move(ref, os.path.join(dd, os.path.basename(ref)))
            undo.append({"type": "mac-agent", "from": os.path.join(dd, os.path.basename(ref)), "to": ref})
            fixed(f"switched off {name} (file moved to {dd})")
        elif kind == "Login Item":
            path = run(["osascript", "-e", f'tell application "System Events" to get the path of login item "{name}"']).strip()
            run(["osascript", "-e", f'tell application "System Events" to delete login item "{name}"'])
            undo.append({"type": "mac-login", "name": name, "path": path}); fixed(f"removed login item {name}")
        else: say(f"  {name} belongs to all users/the system; switch it off in System Settings > General > Login Items & Extensions."); return
    else:
        if kind.startswith("Run key"):
            hive, val = ref.split("|", 1)
            ps(f"Remove-ItemProperty '{hive}:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run' -Name '{name}'")
            undo.append({"type": "win-run", "hive": hive, "name": name, "value": val}); fixed(f"switched off {name} (Run key {hive})")
        else:
            dd = os.path.join(os.path.dirname(ref), "..", "Startup (disabled by Unbrick)"); os.makedirs(dd, exist_ok=True)
            shutil.move(ref, os.path.join(dd, name)); undo.append({"type": "move", "from": os.path.join(dd, name), "to": ref})
            fixed(f"moved {name} out of the Startup folder")
    save_undo(UNDO, undo); say("  Undo puts it back. Restart the computer to feel the difference.")

def undo_all():
    undo = load_undo(UNDO)
    if not undo: say("Nothing to undo."); return
    for u in reversed(undo):
        t = u["type"]
        if t in ("mac-agent", "move"):
            shutil.move(u["from"], u["to"])
            if t == "mac-agent": run(["launchctl", "load", u["to"]])
            fixed(f"put back {os.path.basename(u['to'])}")
        elif t == "mac-login":
            run(["osascript", "-e", f'tell application "System Events" to make login item at end with properties {{path:"{u["path"]}", hidden:false}}']); fixed(f"put back login item {u['name']}")
        elif t == "win-run":
            v = u["value"].replace("'", "''")
            ps(f"New-ItemProperty '{u['hive']}:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run' -Name '{u['name']}' -Value '{v}' -Force"); fixed(f"put back {u['name']}")
    save_undo(UNDO, [])

if __name__ == "__main__":
    if sys.argv[1:] == ["undo"]: header("start-up cleaner (undo)"); undo_all(); sys.exit()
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
