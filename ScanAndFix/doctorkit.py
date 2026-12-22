"""Shared helpers for the small Unbrick repair doctors (audio, bluetooth, display, startup, browser, battery).
Plain-English output, PROBLEM / FIXED lines, read-only unless MODE=auto (the GUI's Fix button is the "yes")."""
import os, sys, json, time, platform, subprocess, tempfile
OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
HERE = os.path.dirname(os.path.abspath(__file__))
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
HOME = os.path.expanduser("~")
PROBLEMS = []

def say(s=""): print(s, flush=True)
def ok(s): say(f"  ok: {s}")
def how(s): say(f"  (How it works: {s})")
def problem(what, todo): PROBLEMS.append(what); say(f"  PROBLEM: {what}"); say(f"     What to do: {todo}")
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}")
def run(cmd, t=30):
    try: return subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace").stdout
    except Exception: return ""
def ps(script, t=60):
    # ask for UTF-8 both ways, or names with accents come back garbled
    script = "try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false } catch {}; " + script
    try: return subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script], capture_output=True, timeout=t).stdout.decode("utf-8", "replace").replace("\r\n", "\n")
    except Exception: return ""
def ps_json(script, t=60):
    try: j = json.loads(ps(script + " | ConvertTo-Json -Depth 4 -Compress", t) or "null")
    except Exception: return []
    return j if isinstance(j, list) else ([j] if j else [])
def wants_fix(): return MODE == "auto"
def sudo_ok(cmd): return subprocess.run(["sudo", "-n"] + cmd, capture_output=True).returncode == 0

def reports_dir():
    for d in (os.path.join(STICK, "Reports"), os.path.join(tempfile.gettempdir(), "unbrick-reports")):
        try:
            os.makedirs(d, exist_ok=True); open(os.path.join(d, ".w"), "w").close(); os.remove(os.path.join(d, ".w")); return d
        except OSError: continue
    return tempfile.gettempdir()
def undo_file(name): return os.path.join(reports_dir(), f"{name}-undo.json")
def load_undo(name):
    try: return json.load(open(undo_file(name)))
    except Exception: return []
def save_undo(name, items): json.dump(items, open(undo_file(name), "w"), indent=1)

def header(name):
    say(f"Unbrick {name}" + (" (fix mode)" if wants_fix() else " (check only, nothing is changed)"))
def summary():
    say("")
    if PROBLEMS:
        say(f"Summary: {len(PROBLEMS)} problem(s) found:")
        for p in PROBLEMS: say(f"  - {p}")
        if not wants_fix(): say("Nothing was changed. Press Fix to apply the safe fixes.")
    else: say("Summary: no problems found.")
