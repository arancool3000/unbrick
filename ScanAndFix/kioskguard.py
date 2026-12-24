"""Unbrick Kiosk guardian: set up a self-fixing kiosk, signage or TV-display PC (Windows 10/11).

If the kiosk app crashes, hangs or closes, the public never sees the Windows desktop: a black "Restarting..." screen
covers everything and the app is back within seconds. Error pop-ups are closed, crash loops lead to a restart and
then a friendly "Out of order" screen, and the IT team can get a heartbeat file or webhook.

  kioskguard.py status
  kioskguard.py install --app <exe path or https:// URL> [--args "..."] [--message "..."] [--restart-time 04:00]
                [--kiosk-user NAME] [--webhook URL] [--quiet] [--hide-explorer] [--open-hours 07-23]
  kioskguard.py uninstall

Every change is written to undo.json first, and uninstall puts every setting back as it was.
Passwords are never stored: auto sign-in is explained (Sysinternals Autologon keeps the password encrypted)."""
import os, sys, json, time, shutil, argparse, platform, subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
OS = platform.system()
DIR = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "Unbrick", "KioskGuard")
CFG, UNDO, LOG = (os.path.join(DIR, n) for n in ("kioskguard.json", "undo.json", "kioskguard.log"))
TASK, NIGHT = "Unbrick Kiosk guardian", "Unbrick Kiosk guardian nightly restart"

def say(s=""): print(s, flush=True)
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}")
def run(cmd, t=60):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace"); return r.returncode, r.stdout + r.stderr
    except Exception as e: return 1, str(e)
def ps(script, t=60): return run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script], t)

def is_admin():
    try:
        import ctypes; return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception: return False

def load(path, default):
    try:
        with open(path, encoding="utf-8") as f: return json.load(f)
    except Exception: return default
def save(path, data):
    os.makedirs(DIR, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f: json.dump(data, f, indent=1)

# ---------- registry with undo ----------
def reg_set(undo, hive, key, name, value, kind="DWORD"):
    """Set a registry value, recording the old value in undo first."""
    import winreg
    H = {"HKLM": winreg.HKEY_LOCAL_MACHINE, "HKU": winreg.HKEY_USERS}[hive]
    T = {"DWORD": winreg.REG_DWORD, "SZ": winreg.REG_SZ}[kind]
    old = None
    try:
        with winreg.OpenKey(H, key) as k: v, t = winreg.QueryValueEx(k, name); old = {"value": v, "type": t}
    except OSError: pass
    undo.append({"do": "reg", "hive": hive, "key": key, "name": name, "old": old}); save(UNDO, undo)
    with winreg.CreateKeyEx(H, key, 0, winreg.KEY_SET_VALUE) as k: winreg.SetValueEx(k, name, 0, T, value)

def reg_restore(item):
    import winreg
    H = {"HKLM": winreg.HKEY_LOCAL_MACHINE, "HKU": winreg.HKEY_USERS}[item["hive"]]
    if item["old"] is None:
        try:
            with winreg.OpenKey(H, item["key"], 0, winreg.KEY_SET_VALUE) as k: winreg.DeleteValue(k, item["name"])
        except OSError: pass
    else:
        with winreg.CreateKeyEx(H, item["key"], 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, item["name"], 0, item["old"]["type"], item["old"]["value"])

# ---------- kiosk user hive (for the custom shell) ----------
def user_sid(user):
    q = user.replace("'", "''")
    c, out = ps(f"(New-Object System.Security.Principal.NTAccount('{q}')).Translate([System.Security.Principal.SecurityIdentifier]).Value")
    sid = out.strip().splitlines()[-1].strip() if out.strip() else ""
    return sid if sid.startswith("S-1-") else ""

def open_user_hive(user, undo):
    """Returns the HKU subkey for the user's settings, loading their NTUSER.DAT if they are not signed in."""
    sid = user_sid(user)
    if not sid: return None
    c, _ = run(["reg", "query", f"HKU\\{sid}"], 20)
    if c == 0: return sid
    c, prof = ps(f"(Get-CimInstance Win32_UserProfile | Where-Object SID -eq '{sid}').LocalPath")
    dat = os.path.join(prof.strip(), "NTUSER.DAT") if prof.strip() else ""
    if not dat or not os.path.exists(dat): return None
    c, _ = run(["reg", "load", r"HKU\UnbrickKiosk", dat], 30)
    return "UnbrickKiosk" if c == 0 else None

def close_user_hive(sub):
    if sub == "UnbrickKiosk":
        import gc; gc.collect(); run(["reg", "unload", r"HKU\UnbrickKiosk"], 30)

# ---------- status ----------
def status():
    say("Unbrick Kiosk guardian")
    c, out = run(["schtasks", "/Query", "/TN", TASK, "/FO", "LIST"], 20)
    on = c == 0
    say(f"  Installed: {'yes' if on else 'no'}")
    if on:
        st = [l for l in out.splitlines() if l.strip().lower().startswith("status")]
        if st: say("  Task " + st[0].strip())
    cfg = load(CFG, None)
    if cfg:
        say("  Settings:")
        for k in ("app", "args", "message", "kioskUser", "restartTime", "hungSeconds", "maxCrashes", "crashWindowMinutes", "webhook", "heartbeatFile"):
            if cfg.get(k) not in (None, ""): say(f"    {k}: {cfg[k]}")
        say(f"    pop-ups auto-closed: {', '.join(cfg.get('closeTitles', []))}")
    hb = load((cfg or {}).get("heartbeatFile") or os.path.join(DIR, "heartbeat.json"), None)
    try: stale = time.time() - time.mktime(time.strptime(hb["time"], "%Y-%m-%dT%H:%M:%S")) > 300        # it reports every minute
    except (TypeError, KeyError, ValueError): stale = False
    if hb: say(f"  Last heartbeat: {hb.get('time')}  app running: {hb.get('appRunning')}  state: {hb.get('state')}")
    if os.path.exists(os.path.join(DIR, "pause")): say("  PAUSED for maintenance (delete the 'pause' file in the folder below to resume).")
    undo = load(UNDO, [])
    if undo: say(f"  Extra settings changed (all reversed by Remove): {len(undo)}")
    if os.path.exists(LOG):
        say("  Recent events:")
        try:
            with open(LOG, encoding="utf-8", errors="replace") as f: lines = f.readlines()[-8:]
            for l in lines: say("    " + l.rstrip())
        except OSError: pass
    say(f"  Folder: {DIR}"); say("")
    if not on: say("Result: this screen is not protected. Next: type the kiosk app's .exe path or web address and press Install.")
    elif os.path.exists(os.path.join(DIR, "pause")): say("Result: protection is paused. Next: delete the file called 'pause' in the folder above when you have finished.")
    elif not hb: say("Result: installed, but it hasn't run yet. Next: sign out and in again as the kiosk's user.")
    elif hb.get("state") == "outoforder": say("Result: the app keeps crashing, so the screen shows 'Out of order'. Next: fix or reinstall the app, then restart this PC.")
    elif stale: say(f"Result: installed, but it hasn't reported since {hb.get('time')}. Next: restart this PC and sign in as the kiosk's user.")
    else: say("Result: this screen is protected and the app is running. Next: nothing to do." if hb.get("appRunning") else "Result: this screen is protected; the app is being restarted now. Next: check again in a minute.")

# ---------- install ----------
def task_xml_args(ps1):
    return f'-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "{ps1}" run'

def install(a):
    app = (a.app or "").strip().strip('"')
    if not app: say("Type the kiosk app's .exe path or web address first."); return 1
    is_url = app.lower().startswith(("http://", "https://"))
    if not is_url and not os.path.exists(app):
        say(f"PROBLEM: can't find {app}. Type the full path to the kiosk app's .exe, or a web address starting https://"); return 1
    if a.restart_time and not (len(a.restart_time) == 5 and a.restart_time[2] == ":" and a.restart_time.replace(":", "").isdigit()):
        say("Restart time must look like 04:00."); return 1
    os.makedirs(DIR, exist_ok=True)
    ps1 = os.path.join(DIR, "kioskguard.ps1")
    shutil.copy2(os.path.join(HERE, "kioskguard.ps1"), ps1)
    try: os.remove(os.path.join(DIR, "stop"))          # left by an earlier Remove: the guardian would quit at once
    except OSError: pass
    old = load(CFG, {})
    cfg = {**old,
        "app": app, "args": a.args or "", "isUrl": is_url,
        "message": a.message or old.get("message") or "Restarting, back in a moment...",
        "outOfOrderMessage": old.get("outOfOrderMessage") or "Sorry, this screen is out of order. Please ask a member of staff.",
        "brandColor": old.get("brandColor") or "#000000",
        "kioskUser": a.kiosk_user or old.get("kioskUser") or "",
        "restartTime": a.restart_time or old.get("restartTime") or "",
        "hungSeconds": old.get("hungSeconds", 15), "maxCrashes": old.get("maxCrashes", 5), "crashWindowMinutes": old.get("crashWindowMinutes", 10),
        "maxReboots": old.get("maxReboots", 2), "keepInFront": old.get("keepInFront", True),
        "closeTitles": old.get("closeTitles") or ["*has stopped working*", "*is not responding*", "*Windows Error Reporting*",
            "Problem Reporting*", "Restart required*", "*Windows Update*", "Activate Windows*", "*Low Disk Space*", "*low on disk space*",
            "Microsoft Windows", "*Program Compatibility Assistant*"],
        "minFreeGB": old.get("minFreeGB", 2), "maxTempC": old.get("maxTempC", 85),
        "heartbeatFile": old.get("heartbeatFile") or os.path.join(DIR, "heartbeat.json"),
        "webhook": a.webhook or old.get("webhook") or ""}
    save(CFG, cfg)
    say(f"  Settings saved to {CFG} (edit it any time; the guardian re-reads it every minute).")

    user = cfg["kioskUser"]
    principal = (f"New-ScheduledTaskPrincipal -UserId '{user.replace(chr(39), chr(39) * 2)}' -LogonType Interactive -RunLevel Highest" if user
                 else "New-ScheduledTaskPrincipal -GroupId 'S-1-5-32-545' -RunLevel Highest")
    script = f"""$ErrorActionPreference='Stop'
$act = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument '{task_xml_args(ps1)}'
$logon = New-ScheduledTaskTrigger -AtLogOn
$rep = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 1)
$logon.Repetition = $rep.Repetition
$set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName '{TASK}' -Action $act -Trigger $logon -Settings $set -Principal ({principal}) -Force | Out-Null
'ok'"""
    c, out = ps(script, 90)
    if "ok" not in out:
        say("PROBLEM: Windows would not create the scheduled task:"); say("  " + out.strip()[-400:]); return 1
    fixed("Kiosk guardian is installed: it starts at sign-in, restarts itself if closed, and keeps the app on screen.")
    if cfg["restartTime"]:
        c, out = run(["schtasks", "/Create", "/F", "/TN", NIGHT, "/SC", "DAILY", "/ST", cfg["restartTime"], "/RU", "SYSTEM", "/RL", "HIGHEST",
                      "/TR", "shutdown.exe /r /f /t 30 /c \"Unbrick Kiosk guardian nightly restart\""], 30)
        if c == 0: fixed(f"Nightly restart at {cfg['restartTime']} (clears memory leaks and pending updates).")
        else: say("  Could not set the nightly restart: " + out.strip()[-200:])

    undo = load(UNDO, [])
    if a.quiet:
        say("  No interruptions:")
        WER = r"SOFTWARE\Microsoft\Windows\Windows Error Reporting"
        reg_set(undo, "HKLM", WER, "DontShowUI", 1)
        reg_set(undo, "HKLM", r"SOFTWARE\Policies\Microsoft\Windows\Windows Error Reporting", "DontShowUI", 1)
        reg_set(undo, "HKLM", r"SOFTWARE\Policies\Microsoft\Windows\Explorer", "DisableNotificationCenter", 1)
        reg_set(undo, "HKLM", r"SOFTWARE\Policies\Microsoft\Windows\CurrentVersion\PushNotifications", "NoToastApplicationNotification", 1)
        reg_set(undo, "HKLM", r"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU", "NoAutoRebootWithLoggedOnUsers", 1)
        s, e = 7, 23
        try: s, e = (int(x) for x in (a.open_hours or "07-23").split("-"))
        except ValueError: say("  Opening hours not understood (they look like 07-23); using 07-23.")
        s, e = s % 24, e % 24
        if s == e or (e - s) % 24 > 18: e = (s + 18) % 24   # Windows allows at most 18 active hours
        reg_set(undo, "HKLM", r"SOFTWARE\Microsoft\WindowsUpdate\UX\Settings", "ActiveHoursStart", s)
        reg_set(undo, "HKLM", r"SOFTWARE\Microsoft\WindowsUpdate\UX\Settings", "ActiveHoursEnd", e)
        fixed(f"Crash dialogs hidden, notifications off, and Windows Update won't restart during {s:02d}:00-{e:02d}:00" + (" (updates finish at the nightly restart)." if cfg["restartTime"] else "."))
    if a.hide_explorer:
        if not user: say("  Explorer shell: skipped. Give --kiosk-user (the dedicated kiosk account) so admins still get a normal desktop.")
        else:
            sub = open_user_hive(user, undo)
            if not sub: say(f"  Explorer shell: could not open {user}'s settings (has the account signed in at least once?). Skipped.")
            else:
                shell = f'powershell.exe {task_xml_args(ps1)}'
                key = sub + r"\Software\Microsoft\Windows NT\CurrentVersion\Winlogon"
                sid = user_sid(user)
                try:
                    reg_set(undo, "HKU", key, "Shell", shell, "SZ")
                    undo[-1]["key"] = f"{sid}\\Software\\Microsoft\\Windows NT\\CurrentVersion\\Winlogon"; undo[-1]["user"] = user; save(UNDO, undo)
                    fixed(f"When {user} signs in, the guardian runs instead of Explorer: no desktop, Start menu or taskbar, ever.")
                    say("     Admins signing in with their own account still get the normal desktop.")
                finally: close_user_hive(sub)
    say("")
    say("  Auto sign-in (recommended, done by you): run Sysinternals Autologon (free from Microsoft: learn.microsoft.com/sysinternals/downloads/autologon),")
    say(f"  type the kiosk account{' ' + user if user else ''} and its password. It stores the password encrypted (LSA secret); Unbrick never stores it.")
    say("  Maintenance: create an empty file called 'pause' in the folder below and the guardian stops interfering until you delete it.")
    say(f"  Folder: {DIR}")
    say(""); say("Result: installed. Next: sign out and in again as the kiosk's user, and watch the app come up. Remove puts every setting back.")
    return 0

# ---------- uninstall ----------
def uninstall():
    if os.path.isdir(DIR): open(os.path.join(DIR, "stop"), "w").close()   # the watchdog sees this and exits cleanly
    run(["schtasks", "/Delete", "/F", "/TN", TASK], 30); run(["schtasks", "/Delete", "/F", "/TN", NIGHT], 30)
    ps("Get-CimInstance Win32_Process -Filter \"Name='powershell.exe'\" | Where-Object { $_.CommandLine -like '*kioskguard.ps1*' -and $_.ProcessId -ne $PID } | "
       "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }", 60)
    if run(["schtasks", "/Query", "/TN", TASK], 20)[0] == 0: say("PROBLEM: Windows would not remove the guardian's scheduled task. Your settings were not put back yet; try again as administrator."); return 1
    fixed("Kiosk guardian stopped and its scheduled tasks removed.")
    undo = load(UNDO, []); bad = 0
    for item in reversed(undo):
        try:
            if item.get("user"):
                sub = open_user_hive(item["user"], [])
                if not sub: raise OSError("hive")
                item = {**item, "key": item["key"] if sub != "UnbrickKiosk" else "UnbrickKiosk\\" + item["key"].split("\\", 1)[1]}
                try: reg_restore(item)
                finally: close_user_hive(sub)
            else: reg_restore(item)
        except Exception as e:
            bad += 1; say(f"  Could not put back {item.get('key')}\\{item.get('name')}: {e}")
    if undo and not bad: fixed(f"All {len(undo)} extra setting(s) put back as they were.")
    if not bad:
        for n in (UNDO, CFG, os.path.join(DIR, "kioskguard.ps1"), os.path.join(DIR, "stop")):
            try: os.remove(n)
            except OSError: pass
    say(f"  The log is kept in {DIR} for your records."); say("")
    say(f"Result: the guardian is off, but {bad} setting(s) could not be put back. Next: press Remove again as administrator." if bad else "Result: removed; every setting is back as it was. Next: restart this PC to finish.")
    return 1 if bad else 0

def main():
    p = argparse.ArgumentParser(description="Unbrick Kiosk guardian")
    p.add_argument("action", nargs="?", default="status", choices=["status", "install", "uninstall"])
    p.add_argument("--app"); p.add_argument("--args"); p.add_argument("--message"); p.add_argument("--restart-time")
    p.add_argument("--kiosk-user"); p.add_argument("--webhook"); p.add_argument("--open-hours")
    p.add_argument("--quiet", action="store_true", help="no crash dialogs, notifications or update restarts during opening hours")
    p.add_argument("--hide-explorer", action="store_true", help="run the guardian instead of Explorer for the kiosk user")
    a = p.parse_args()
    if OS != "Windows":
        say("Kiosk guardian protects Windows kiosk, signage and TV-display PCs. Run Unbrick on that PC."); return 1
    if a.action == "status": status(); return 0
    if not is_admin(): say("Kiosk guardian needs administrator rights. Open Unbrick as administrator."); return 1
    return install(a) if a.action == "install" else uninstall()

if __name__ == "__main__":
    sys.exit(main())
