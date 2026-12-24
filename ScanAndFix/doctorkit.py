"""Shared helpers for the small Unbrick repair doctors (audio, bluetooth, display, startup, browser, battery).
Plain-English output, PROBLEM / FIXED lines, read-only unless MODE=auto (the GUI's Fix button is the "yes")."""
import os, re, sys, json, time, platform, subprocess, tempfile, functools
OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
HERE = os.path.dirname(os.path.abspath(__file__))
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
HOME = os.environ.get("UNBRICK_HOME") or os.path.expanduser("~")   # the app runs tools as admin: "~" would be the admin's
PROBLEMS, TODO, DONE, CURED, UNCHECKED = [], {}, [], [], []

def say(s=""): print(s, flush=True)
def ok(s): say(f"  ok: {s}")
def how(s): say(f"  (How it works: {s})")
def problem(what, todo): PROBLEMS.append(what); TODO[what] = todo; say(f"  PROBLEM: {what}"); say(f"     What to do: {todo}")
def unchecked(s): UNCHECKED.append(s); say(f"  Couldn't check: {s}")   # never counts as "all good"
def fixed(s, cures=None):
    """cures: the problem() this puts right, so the summary doesn't list it as still to do."""
    DONE.append(s); say(f"  {time.strftime('%H:%M:%S')} FIXED {s}")
    if cures: CURED.append(cures)
    if cures in PROBLEMS: PROBLEMS.remove(cures)

def person():
    """The user id of whoever is at the screen when this runs as admin (as it does in the Mac and Linux app), else None."""
    if OS == "Windows" or os.geteuid() != 0: return None
    for v in ("UNBRICK_UID", "SUDO_UID", "PKEXEC_UID"):
        u = os.environ.get(v, "")
        if u.isdigit() and int(u): return int(u)
    try: return os.stat(HOME).st_uid or None
    except OSError: return None
def own(path):
    """Something made as admin in a person's own folder belongs to that person."""
    u = person()
    if u:
        try: os.lchown(path, u, os.lstat(HOME).st_gid)
        except OSError: pass
    return path
@functools.lru_cache(None)
def session(uid):
    """Linux: how to reach this person's screen and sound, as their own programs know it."""
    keys = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS"); best = {}
    for p in os.listdir("/proc"):
        try:
            if not p.isdigit() or os.stat("/proc/" + p).st_uid != uid: continue
            with open(f"/proc/{p}/environ", errors="replace") as f: e = dict(x.split("=", 1) for x in f.read().split("\0") if "=" in x)
        except OSError: continue
        e = {k: e[k] for k in keys if e.get(k)}
        if len(e) > len(best): best = e
    return {"XDG_RUNTIME_DIR": f"/run/user/{uid}", "DBUS_SESSION_BUS_ADDRESS": f"unix:path=/run/user/{uid}/bus", **best}
def as_user(cmd):
    """The command as the person at the screen runs it: sound, screen and settings answer for whoever asks."""
    uid = person()
    if uid is None: return cmd
    if OS == "Darwin": return ["launchctl", "asuser", str(uid), "sudo", "-n", "-H", "-u", f"#{uid}"] + cmd
    import pwd
    try: name = pwd.getpwuid(uid).pw_name
    except KeyError: return cmd
    return ["runuser", "-u", name, "--", "env", f"HOME={HOME}"] + [f"{k}={v}" for k, v in session(uid).items()] + cmd
PERSONAL = {"osascript", "defaults", "pactl", "wpctl", "xrandr"}
def personal(cmd): return as_user(cmd) if PERSONAL & set(cmd[:3]) else cmd

def run(cmd, t=30):
    try: return subprocess.run(personal(cmd), capture_output=True, text=True, timeout=t, errors="replace").stdout
    except Exception: return ""
# ask for UTF-8, or names with accents come back garbled
PS_UTF8 = "try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false } catch {}; "
def ps(script, t=60):
    try: return subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", PS_UTF8 + script], capture_output=True, timeout=t).stdout.decode("utf-8", "replace").replace("\r\n", "\n")
    except Exception: return ""
def ps_json(script, t=60):
    try: j = json.loads(ps(script + " | ConvertTo-Json -Depth 4 -Compress", t) or "null")
    except Exception: return []
    return j if isinstance(j, list) else ([j] if j else [])
def mac_page(kind):
    """One page of System Information, or None if macOS didn't give it. As JSON: the plain text is in the Mac's own language."""
    try: return json.loads(run(["system_profiler", "-json", kind], 60))[kind]
    except Exception: return None   # also every macOS before 10.15
def mac_bluetooth(page):
    """(on: True, False or None if unknown, [(device, connected, lowest battery % or None)]) from SPBluetoothDataType, macOS 10.15 and later."""
    b = next((x for x in page or [] if isinstance(x, dict)), {}); c = b.get("controller_properties") or b.get("local_device_title") or {}
    state = str(c.get("controller_state") or c.get("general_power") or "").lower(); devs = []
    for key, linked in (("device_connected", True), ("device_not_connected", False), ("device_title", None)):   # device_title: macOS 11 and earlier
        for name, d in [kv for x in b.get(key) or [] if isinstance(x, dict) for kv in x.items()]:
            d = d if isinstance(d, dict) else {}; low = [int(m) for k, v in d.items() if "battery" in k.lower() for m in re.findall(r"(\d+)%", str(v))]
            devs.append((name, str(d.get("device_isconnected", "")).lower().endswith("yes") if linked is None else linked, min(low) if low else None))
    return (False if state.endswith("off") else True if state.endswith("on") else None), devs
def wants_fix(): return MODE == "auto"
def sudo_ok(cmd):
    try: return subprocess.run(["sudo", "-n"] + cmd, capture_output=True, timeout=30).returncode == 0
    except Exception: return False
def restart(name, t=8):
    """Stop a part of macOS that macOS itself starts again. True only once a new one is seen running."""
    old = run(["pgrep", "-x", name]).split(); end = time.time() + t
    if not sudo_ok(["killall", name]): return False
    while time.time() < end:
        time.sleep(0.5); now = run(["pgrep", "-x", name]).split()
        if now and not set(now) & set(old): return True
    return False

def reports_dir():
    for d in (os.path.join(STICK, "Reports"), os.path.join(tempfile.gettempdir(), "unbrick-reports")):
        try:
            os.makedirs(d, exist_ok=True); open(os.path.join(d, ".w"), "w").close(); os.remove(os.path.join(d, ".w")); return d
        except OSError: continue
    return tempfile.gettempdir()
def undo_file(name): return os.path.join(reports_dir(), f"{name}-undo.json")
def load_undo(name):
    try:
        with open(undo_file(name)) as f: return json.load(f)
    except Exception: return []
def save_undo(name, items):
    p = undo_file(name)   # written beside it first: a stick pulled out halfway must not cost anyone their undo
    with open(p + ".new", "w") as f: json.dump(items, f, indent=1); f.flush(); os.fsync(f.fileno())
    os.replace(p + ".new", p)

_AHEAD = {}
def ahead(ask, *jobs):
    """Slow questions that don't depend on each other are put side by side. Each job: (command, more arguments for ask)."""
    import threading
    gate = threading.Semaphore(4)
    for cmd, *more in jobs:
        box = []
        def go(cmd=cmd, more=more, box=box):
            with gate:
                try: box.append(ask(cmd, *more))
                except Exception: pass
        t = threading.Thread(target=go, daemon=True); _AHEAD[tuple(cmd)] = (t, box); t.start()
def asked(cmd):
    """The answer to a question put ahead (waiting for it if need be), or None."""
    j = _AHEAD.pop(tuple(cmd), None)
    if not j: return None
    j[0].join(); return j[1][0] if j[1] else None

def header(name):
    say(f"Unbrick {name}" + (" (fix mode)" if wants_fix() else " (check only, nothing is changed)"))
def upper1(s): return s[:1].upper() + s[1:]
def things(n): return f"{n} thing" + ("" if n == 1 else "s")
def summary():
    """Ends with one line: what was found and the best next step."""
    say("")
    if not PROBLEMS: say(f"Summary: {things(len(DONE))} fixed, nothing else found." if DONE else "Summary: no problems found."); return
    if len(PROBLEMS) > 1:
        say("Also left:" if CURED else "Also found:")
        for p in PROBLEMS[1:]: say(f"  - {p}")
    if DONE and not CURED: say(f"Summary: {things(len(DONE))} fixed (listed above). Press Check to see what is left."); return   # this tool doesn't say what each fix put right
    first = PROBLEMS[0]; what = first + ". " + upper1(TODO.get(first, ""))
    say(f"Summary: {things(len(DONE))} fixed. Still to do: {what}" if DONE else f"Summary: {things(len(PROBLEMS))} found. {'Start with: ' if len(PROBLEMS) > 1 else ''}" + (what if len(PROBLEMS) > 1 else upper1(what)))
def finish():
    if UNCHECKED and not PROBLEMS: say(""); say(f"Summary: nothing wrong seen, but {UNCHECKED[0].rstrip('.')}, so this isn't an all-clear.")
    else: summary()
