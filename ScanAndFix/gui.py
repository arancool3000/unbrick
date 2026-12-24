#!/usr/bin/env python3
"""Repair Stick GUI. A small local web app: opens in the browser, runs the stick's tools, shows live output.
Works on Windows (bundled Python), Mac, Linux and Raspberry Pi with only the Python standard library.

  python3 gui.py            (the Start Here launchers do this, with admin rights)

Security: listens on 127.0.0.1 only, on a random port, and every request must carry a random token that
only the page opened by this program knows, so no website can trigger repairs on this computer.

No raw errors: every input is checked before a job starts (a plain reason comes back if it can't), and a
job's output is cleaned on the way to the page: Python tracebacks and shell error lines become one
plain-English line saying what went wrong and what to do next.
"""
import os, sys
# Runs one of the stick's tools: this line, then the tool and its words. Windows' small Python (Tools/Windows/python) doesn't
# look for a tool's helper files next to it, so say where they are.
RUN = "import os, sys; sys.argv.pop(0); __file__ = os.path.abspath(sys.argv[0]); sys.path.insert(0, os.path.dirname(__file__)); exec(compile(open(__file__, 'rb').read(), __file__, 'exec'))"

def as_python(a):
    """The packaged app has a whole Python inside. "Unbrick tool.py ..." (also -c and -m) uses it as one, so the tools work on
    a computer without Python: most Macs, and any PC with the phone edition of the stick."""
    import traceback, types
    for f in (sys.stdout, sys.stderr):
        if f: f.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    while len(a) > 1 and a[0] in ("-I", "-S", "-E", "-B", "-u"): a = a[1:]
    m = sys.modules["__main__"] = types.ModuleType("__main__"); rc = 0
    try:
        if a[0] == "-m":
            import runpy; sys.argv = a[1:]; runpy.run_module(a[1], run_name="__main__", alter_sys=True)
        elif a[0] == "-c": sys.argv = ["-c", *a[2:]]; exec(a[1], m.__dict__)
        else: sys.argv = ["-c", *a]; exec(RUN, m.__dict__)
    except SystemExit as ex:
        rc = ex.code if isinstance(ex.code, int) else 1 if ex.code else 0
        if isinstance(ex.code, str): print(ex.code, file=sys.stderr)
    except KeyboardInterrupt: rc = 130
    except BaseException: traceback.print_exc(); rc = 1
    sys.exit(rc)

def _for_the_tools():
    """Never called: the packaged app carries only the parts of Python named somewhere in this file, so here are the ones the tools use."""
    import argparse, array, base64, binascii, bisect, bz2, calendar, collections, configparser, contextlib, csv, ctypes, ctypes.util, datetime, difflib, email.utils
    import errno, fcntl, fnmatch, functools, gc, getpass, glob, gzip, hashlib, html, http.client, importlib.util, io, ipaddress, lzma, math, mmap, msvcrt, pathlib, plistlib, pty
    import pwd, random, runpy, select, shlex, socket, sqlite3, ssl, stat, statistics, string, struct, tarfile, tempfile, termios, traceback, tty, unicodedata
    import urllib.error, uuid, winreg, xml.parsers.expat, zipfile, zlib
    import AppKit, Foundation, Quartz, objc      # Stash on the Mac's desktop (pet/)

if __name__ == "__main__" and len(sys.argv) > 1 and getattr(sys, "frozen", False) and (sys.argv[1].endswith(".py") or sys.argv[1] in ("-I", "-c", "-m", "-u", "-B")):
    as_python(sys.argv[1:])

import http.server, urllib.request, atexit, errno, filecmp, json, platform, queue, re, secrets, shutil, signal, socketserver, stat, subprocess, threading, time, urllib.parse, webbrowser

def bundled(name):
    """A file the packaged app carries inside itself, "" when there is none."""
    f = os.path.join(getattr(sys, "_MEIPASS", ""), name)
    return f if getattr(sys, "frozen", False) and os.path.isfile(f) else ""

def as_module(path):
    """A tool as a module, to use what it knows instead of keeping a second copy here."""
    import importlib.util
    sp = importlib.util.spec_from_file_location("unbrick_" + os.path.basename(path)[:-3], path); m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m

def _find_stick():
    """The folder holding ScanAndFix/. In the packaged app that's wherever the app sits on the stick."""
    if os.environ.get("UNBRICK_STICK"): return os.environ["UNBRICK_STICK"]
    p = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__)); up = []
    for _ in range(8):
        up.append(p)
        if os.path.isdir(os.path.join(p, "ScanAndFix")): return p
        if os.path.isdir(os.path.join(p, "System files", "ScanAndFix")): return os.path.join(p, "System files")
        p = os.path.dirname(p)
    # installed in Applications / Program Files: use whichever Unbrick drive is plugged in
    import glob, string
    roots = (glob.glob("/Volumes/*") + glob.glob("/media/*/*") + glob.glob("/run/media/*/*") +
             [f"{d}:\\" for d in string.ascii_uppercase if os.name == "nt"])
    for r in roots:
        for c in (os.path.join(r, "System files"), r):
            if os.path.isfile(os.path.join(c, "ScanAndFix", "gui.html")): return c
    # none is whole: a stick whose update was cut short has lost some of these files, and has to be found to be mended
    if bundled("selfcheck.py"):
        at = as_module(bundled("selfcheck.py")).stick_at
        for r in up + roots:
            if at(r): return at(r)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STICK = _find_stick(); HERE = os.path.join(STICK, "ScanAndFix")
TOKEN = os.environ.get("UNBRICK_TOKEN") or secrets.token_urlsafe(24); OS = platform.system()   # Windows / Darwin / Linux
# Inside the stick's own rescue system (rescue/rootfs/usr/local/sbin/unbrick-start): already root, and the
# computer's own systems are repaired from outside by offline-repair.sh. Wi-Fi and restart/switch off are offered too.
RESCUE = OS == "Linux" and os.environ.get("UNBRICK_RESCUE") == "1"
PY = "" if getattr(sys, "frozen", False) else sys.executable or "python3"; PICKING = threading.Lock()   # packaged app: python() picks one at first use
MACS = ("/Library/Developer/CommandLineTools/usr/bin/python3", "/Library/Frameworks/Python.framework/Versions/Current/bin/python3")   # Apple's, python.org's

def only_admin_changes(path):
    """True when nobody but an administrator can change this program: the file, each link to it and every folder above them.
    Homebrew's belongs to the person, so any program they run could swap it and get admin rights the next time Unbrick opens."""
    for _ in range(20):
        p = path = os.path.abspath(path)
        while True:
            try: st = os.lstat(p)
            except OSError: return False
            if st.st_uid or not stat.S_ISLNK(st.st_mode) and (st.st_mode & 0o002 or st.st_mode & 0o020 and st.st_gid): return False
            if os.path.dirname(p) == p: break
            p = os.path.dirname(p)
        if not os.path.islink(path): return path == os.path.realpath(path) or only_admin_changes(os.path.realpath(path))
        path = os.path.join(os.path.dirname(path), os.readlink(path))
    return False

def answers(c):
    try: return subprocess.run([c, "-c", "import sys, json, ssl; sys.exit(sys.version_info < (3, 8))"], capture_output=True, stdin=subprocess.DEVNULL, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError): return False

def admin_python():
    """The Python for a step with admin rights (Mac and Linux, started from the scripts instead of the app)."""
    if getattr(sys, "frozen", False): return python()
    for c in (sys.executable, *(MACS if OS == "Darwin" else ("/usr/bin/python3",))):
        if c and only_admin_changes(c) and answers(c): return c
    raise Nope("The Python on this computer can be changed by other programs, so Unbrick won't give it admin rights. " +
               ("Open the Unbrick app on the stick instead: it brings its own." if OS == "Darwin" else "Install the system's own python3 and open Unbrick again."))

def python():
    """The Python that runs the stick's tools: on Windows the small one on the stick (it starts fastest), else the app's own
    (see as_python). Each is tried before it is trusted. Never whatever "python3" happens to be: that can be a placeholder that
    only opens the Microsoft Store or an install box, too old, or, for a helper with admin rights, swapped by another program."""
    global PY
    with PICKING:
        if PY: return PY
        for c in ([os.path.join(STICK, "Tools", "Windows", "python", "python.exe"), sys.executable] if OS == "Windows" else
                  [sys.executable, *(c for c in (MACS if OS == "Darwin" else ("/usr/bin/python3",)) if os.geteuid() or only_admin_changes(c))]):
            if answers(c): PY = c; return c
    raise Nope("Unbrick couldn't start the part that runs this tool. Close Unbrick, open it again and try once more. Repair and Check only work without it.")
STARTING = threading.Lock()
JOBS = {}   # job id -> {"q": Queue, "proc": Popen, "done": bool, "rc": int}

class Nope(Exception):
    """A plain-English reason a job can't start. Shown to the person exactly as written."""

# tools other parts of the stick provide; if one isn't there yet the person gets this name in a plain line

try: import brain_hook               # optional ESP32 status light / screen on the stick; silent when there isn't one
except Exception: brain_hook = None
TOOL_NAMES = {"drivetools.py": "Drive tools", "guardian-unix.sh": "Guardian", "selfcheck.py": "Stick check",
              "servermode.sh": "Server mode", "recover.sh": "Recover files", "protect-heal.sh": "Protect & heal",
              "live-migrate.sh": "Live Migrate", "activerepair.sh": "ActiveRepair", "privacy.py": "Privacy check", "live.py": "Live protection",
              "unlock.py": "Unlock", "analyze-ransomware.py": "Unlock (expert)", "guardian.ps1": "Guardian",
              "ransomware.ps1": "Ransomware check"}
ADMIN_PY = {"drivetools.py"}          # python tools that need admin rights in dev mode (bash tools always get them)
DRIVE_SUBS = ("info", "health", "capacity", "speed", "inspect", "fixunreadable", "wipe")
DRIVE_RISKY = ("capacity", "fixunreadable", "wipe")   # these write over the drive: typed confirmation first

def need(script):
    """Path of a stick tool, or a plain 'not on this stick yet' if it's missing."""
    path = os.path.join(HERE, script)
    if not os.path.isfile(path):
        raise Nope(f"{TOOL_NAMES.get(script, 'This tool')} is not on this stick yet. A newer stick will have it; everything else still works.")
    return path

def sh(script, *args, env=None, stdin=None):
    return ["bash", need(script), *args], env, stdin

def ps(script, *args):
    return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", need(script), *args], None, None

def py(script, *args, env=None, stdin=None):
    path = need(script); return [python(), path, *args], env, stdin

# ---- the stick mends its own damaged files when the app opens (in the background, once) ----
STICK_FILES = threading.Lock()      # mending and updating must not write the stick's files at the same time
HEAL = {"started": False, "done": False, "damaged": False}
def check_cmd(*args):
    """selfcheck.py mends and updates the stick's own files, itself included. The app brings a copy, used when the stick's is
    missing, cut short, or too old to finish an update that was broken off."""
    f, own = os.path.join(HERE, "selfcheck.py"), bundled("selfcheck.py"); good = False
    try:
        with open(f, encoding="utf-8") as h: t = h.read()
        compile(t, f, "exec"); good = "def stick_at(" in t and "sys.exit(main(" in t[-200:]
    except (OSError, ValueError, SyntaxError): pass
    return [python(), own if own and not good else need("selfcheck.py"), *args, "--stick", STICK]

def page_file():
    """The page, "" when the stick has no whole one: an update cut short can leave it missing or half written."""
    try:
        with open(os.path.join(HERE, "gui.html"), encoding="utf-8") as f: t = f.read()
    except (OSError, ValueError): return ""
    return t if "</html>" in t[-200:] else ""

LOOKS = ('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Unbrick</title><style>:root{color-scheme:light dark}'
         'body{font:16px/1.5 -apple-system,Segoe UI,sans-serif;max-width:34em;margin:12vh auto;padding:0 24px}button{font:inherit;padding:.6em 1.4em}pre{white-space:pre-wrap;font:14px/1.5 inherit}</style>')
PLUGIN = LOOKS + "<h1>Plug in your Unbrick stick</h1><p>The app runs the tools on the stick. Plug it in, then close Unbrick and open it again.</p></html>"
MEND = LOOKS + r"""<h1>This stick needs mending</h1>
<p>Some of Unbrick's own files on it are missing or damaged, most likely because an update was cut short. Your computer and your files are not affected.</p>
<p>Connect to the internet, leave the stick plugged in and press the button.</p><p><button id="mend" autofocus>Mend the stick</button></p><p id="s" role="status"></p><pre id="o"></pre>
<script>const T='__TOKEN__',b=document.getElementById('mend'),s=document.getElementById('s'),o=document.getElementById('o');
async function end(){ let t=''; try{ t=await (await fetch('/?t='+T)).text(); }catch(e){} b.disabled=false;
  if(t&&!t.includes('id="mend"')){ s.textContent='Mended.'; b.textContent='Open Unbrick'; b.onclick=()=>location.reload(); } else { s.textContent='Not mended yet. The lines below say why.'; b.textContent='Try again'; } }
b.onclick=async()=>{ b.disabled=true; o.textContent=''; s.textContent='Mending. This can take a few minutes. Leave the stick plugged in.'; let r;
  try{ r=await (await fetch('/run?t='+T,{method:'POST',body:JSON.stringify({action:'selfcheck',what:'update'})})).json(); }catch(e){ r={error:'Unbrick stopped answering. Close it and open it again.'}; }
  if(!r.job){ s.textContent=r.error; b.disabled=false; return; }
  const es=new EventSource('/stream?t='+T+'&job='+r.job); es.onmessage=e=>{ const l=JSON.parse(e.data); if(!l.startsWith('[[')) o.textContent+=l+'\n'; }; es.addEventListener('done',()=>{ es.close(); end(); }); };</script></html>"""

def heal_stick():
    with STICK_FILES:
        try:
            with subprocess.Popen(check_cmd("heal", "--quiet"), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                                  encoding="utf-8", errors="replace", env=dict(os.environ, PYTHONIOENCODING="utf-8")) as p:
                HEAL["proc"] = p; out = p.communicate(timeout=1800)[0]
            HEAL["damaged"] = p.returncode == 1 and "still damaged" in out
        except subprocess.TimeoutExpired: p.terminate()
        except (Nope, OSError, subprocess.SubprocessError): pass      # couldn't look: Settings > Check the stick says why
        finally: HEAL["done"] = True

def expand(f):
    """~ means the person's own folder, also when this helper runs as root (whose ~ is somewhere else)."""
    f = str(f or "").strip()
    return user_home() + f[1:] if f == "~" or f.startswith(("~/", "~\\")) else os.path.expanduser(f)

def scan_cmd(mode):
    if RESCUE and os.path.isfile(os.path.join(HERE, "offline-repair.sh")):
        return sh("offline-repair.sh", env={"MODE": mode, "STICK": STICK, "NOREBOOT": "1", "HANDSFREE": "0"})
    if OS == "Windows": return ps("windows-scan-fix.ps1", "-Mode", mode)
    script = "Mac - Scan and Fix.command" if OS == "Darwin" else "Linux and Pi - Scan and Fix.sh"
    return sh(script, env={"MODE": mode})

# ---- input checks: everything the page sends is checked here before anything runs ----
def choice(p, key, allowed, default=None):
    val = str(p.get(key) or default or "").strip().lower()
    if val not in allowed: raise Nope("That option isn't available. Go back a step and pick one of the buttons.")
    return val

def clean_text(s, n=200):
    """Free text (search words): printable characters only, limited length."""
    return "".join(c for c in str(s or "") if c.isprintable())[:n].strip()

def check_drive(dev, use="read"):
    """The drive must be one the drive picker showed and still be plugged in. use: read / recover / erase."""
    dev = str(dev or "").strip()
    if not dev: raise Nope("Pick a drive first: click one of the drive cards.")
    d = next((x for x in drives() if x.get("dev") == dev), None)
    if not d: raise Nope("That drive isn't plugged in any more. Plug it back in, press Refresh and pick it again.")
    if d.get("stick") and use in ("recover", "erase"):
        raise Nope("That's the Unbrick stick itself. Pick the drive you want to work on instead."
                   if use == "erase" else "That's the Unbrick stick itself, and found files are saved onto it. Pick another drive.")
    if d.get("system") and use == "erase":
        raise Nope("That's the disk this computer runs from, so Unbrick won't erase or rewrite it. Pick another drive.")
    return d

def check_folder(f):
    f = str(f or "").strip()
    if not f: raise Nope("Pick a folder first: click one of the folder cards, or Browse.")
    f = os.path.abspath(expand(f))
    if not os.path.isdir(f): raise Nope("That folder isn't there any more. Pick it again from the list.")
    if os.path.dirname(f) == f: raise Nope("That's a whole disk. Pick a folder inside it, like Documents.")
    real, stick = os.path.realpath(f), os.path.realpath(STICK)
    if real == stick or real.startswith(stick + os.sep) or stick.startswith(real + os.sep):
        raise Nope("That folder holds the Unbrick stick. Pick a folder on this computer, like Documents.")
    return f

def check_file(f, what, optional=False):
    f = str(f or "").strip()
    if not f:
        if optional: return ""
        raise Nope(f"Fill in {what} first.")
    f = os.path.abspath(expand(f))
    if not os.path.isfile(f): raise Nope(f"Couldn't find {what} at that path. Check the spelling, or use the plain Unlock button.")
    return f

def check_types(s):
    words = str(s or "").lower().split()
    if any(not re.fullmatch(r"[a-z0-9]{1,8}", w) for w in words): raise Nope("Pick the kinds of file with the buttons.")
    return " ".join(dict.fromkeys(words))

def homes():
    return [h for h in (["/home/" + d for d in os.listdir("/home")] if os.path.isdir("/home") else []) +
            (["/Users/" + d for d in os.listdir("/Users") if d not in ("Shared",)] if os.path.isdir("/Users") else []) +
            ([os.path.join(os.environ.get("SystemDrive", "C:") + "\\", "Users")] if OS == "Windows" else []) if os.path.isdir(h)]

# ---- the newer tools: one id each, "check" never changes anything, "fix" uses each tool's own safe automatic mode ----
TOOL_NAMES.update({"diskguard.py": "Disk health", "encryption.py": "Encryption check", "fixers/undo/undo-linux.sh": "Undo the last change",
                   "fixers/undo/undo-mac.sh": "Undo the last change", "fixers/undo/undo.ps1": "Undo the last change",
                   "fixers/apps/apps-linux.sh": "Everyday fixes", "fixers/apps/apps-mac.sh": "Everyday fixes", "fixers/apps/apps-windows.ps1": "Everyday fixes",
                   "fixers/gadgets/hwfix.sh": "Hardware workarounds", "fixers/gadgets/hwfix.ps1": "Hardware workarounds",
                   "fixers/gadgets/gadgets.py": "Gadget memory cards", "fixers/selfhosted/selfhosted.py": "Home server fixes",
                   "fixers/brokenfiles/fixfile.py": "Repair broken files", "deeprecover.py": "Deep Recovery", "devices/kindle.py": "Kindle and e-readers",
                   "explain.py": "Explain what went wrong", "report_html.py": "Report", "badusb_guard.py": "USB guard", "phonereviver.py": "Phone reviver"})
TOOL_NAMES.update({"revive.py": "Back from the dead", "louder.py": "Louder speakers", "morememory.py": "Stretch the memory", "settingsguide.py": "The settings guide"})
TOOL_NAMES["hwdetective.py"] = "Hardware detective"; TOOL_NAMES["paperprinter.py"] = "Printer doctor"; ADMIN_PY.add("hwdetective.py")
ADMIN_PY |= {"reinstall.py", "iosrestore.py", "secureboot2026.py", "lifesupport.py", "cardkeeper.py", "scamcheck.py", "behaviour-mac.py", "diskguard.py", "encryption.py", "gadgets.py", "selfhosted.py", "deeprecover.py", "kindle.py", "badusb_guard.py", "paperprinter.py", "privacy.py", "revive.py", "morememory.py", "netdoctor.py"}   # basenames
TOOLS = ('settingsguide', 'revive', 'nopower', 'louder', 'morememory', 'reinstall', 'iosrestore', 'secureboot', 'chromebook', 'lifesupport', 'cardkeeper', 'passwords', 'network', 'shield', 'scamcheck', 'diskhealth', 'grab', 'encryption', 'undo', 'apps', 'hardware', 'gadgets', 'selfhosted', 'brokenfiles', 'deeprecover', 'kindle', 'phones', 'explain', 'report', 'usbguard', 'phonereviver', 'hwdetective', 'disksurgeon', 'disksurgeon.py', 'Disk surgeon', 'phones.sh', 'Phones', 'explain.py', 'Explain what went wrong', 'report_html.py', 'Report', 'badusb_guard.py', 'USB guard', 'phonereviver.py', 'Phone reviver', 'bootdoctor.py', 'Boot doctor', 'scamcheck.py', 'behaviour-mac.py', 'diskguard.py', 'encryption.py', 'gadgets.py', 'selfhosted.py', 'deeprecover.py', 'kindle.py', 'bootdoctor', 'tinyos', 'printer', 'car', 'paperprinter', 'bambu', 'hwdetective.py', 'Hardware detective', 'migrate', 'paperprinter.py', 'slowpc', 'diskspace', 'peripherals', 'drivers', 'backups', 'phonebackups', 'consoles', 'fileopen', 'mcureviver', 'audio', 'bluetooth', 'display', 'startup', 'browser', 'battery', 'fixhelper', 'toolshop', 'kioskguard', 'touchboard', 'formatter', 'projector', 'meetingroom', 'netdrivers', 'tvrescue', 'consolerescue', 'biosrescue', 'outbreak', 'bootloop')

# {"action": "tool", "id": "settingsguide", "what": "open" or "status", "permission": one of these}. "open" is a normal job that runs until its
# window closes (Stop closes it). A good moment to offer it: after the "Full Disk Access" line that plain() writes on a Mac.
PERMISSIONS = ("full-disk", "accessibility", "notifications", "login-items")

def unlock_cmd(p, env):
    """Unlock one encrypted disk with the person's own recovery key or password. The key goes to encryption.py on standard input
    and nowhere else: never on a command line (other programs can read those), in a variable, a log, a report or a message."""
    key = str(p.pop("secret", None) or ""); dev = clean_text(p.get("name"), 120)
    if re.fullmatch(r"(disk\d+(s\d+)*|sd[a-z]+\d*|nvme\d+n\d+(p\d+)?|mmcblk\d+(p\d+)?)", dev): dev = "/dev/" + dev
    if not re.fullmatch(r"[A-Za-z]:" if OS == "Windows" else r"/dev/(mapper/)?[\w.+-]+", dev):
        raise Nope("Type the disk as Check shows it, like " + {"Windows": "D:", "Darwin": "disk3s1"}.get(OS, "/dev/sda3") + ".")
    if not key: raise Nope("Type the recovery key or password for that disk first.")
    if len(key) > 512 or not key.isprintable(): raise Nope("That key has something in it that can't be typed. Type it by hand and try again.")
    kind = "BitLocker" if OS == "Windows" else "" if OS == "Darwin" else \
        subprocess.run(["lsblk", "-d", "-n", "-o", "FSTYPE", dev], capture_output=True, text=True, timeout=20).stdout.strip()
    if OS == "Linux" and kind not in ("", "BitLocker", "crypto_LUKS"): raise Nope("That disk isn't locked, so it doesn't need a key.")
    # Allowed for BitLocker too: with this switch encryption.py and encryption.ps1 keep the key off every command line. An older copy
    # on the stick didn't (dislocker, manage-bde), so it still gets no key. ("": the system can't say what it is: maybe BitLocker.)
    if OS == "Windows" or OS == "Linux" and kind != "crypto_LUKS":
        for f in ("encryption.py", "encryption.ps1")[:2 if OS == "Windows" else 1]:
            with open(need(f), encoding="utf-8", errors="replace") as h:
                if "UNBRICK_KEY_STDIN_ONLY" not in h.read():
                    raise Nope("This stick's older encryption tool can't take a BitLocker key safely. Update the stick (Settings > Check the stick), or type the key in Windows itself.")
    return py("encryption.py", "gate", dev, "fs", "--mode", "ask", "--key-stdin", env={**env, "MODE": "ask", "UNBRICK_KEY_STDIN_ONLY": "1"}, stdin=[key + "\n"])

def tool_cmd(t, what, p):
    mode = {"check": "scan", "fix": "auto"}.get(what, "scan")
    env = {"MODE": mode, "UNBRICK_STICK": STICK}
    per_os = lambda lin, mac, win: (win if OS == "Windows" else mac if OS == "Darwin" else lin)
    if t == "settingsguide":
        perm = choice(p, "permission", PERMISSIONS)
        try: return py("settingsguide.py", what, perm, env=env)
        except Nope:      # no Python to run it with: its own steps, in words
            g = as_module(need("settingsguide.py")).guide(perm)
            raise Nope(g["skip"] or f"Open System Settings yourself and go to {g['place']}. " + " ".join(g["steps"])) from None
    if t == "reinstall": return py("reinstall.py", "repair" if (OS == "Windows" and what == "fix") else "check", env=env)
    if t == "iosrestore": return py("iosrestore.py", *(["update"] if what == "fix" else []), env=env)
    if t == "secureboot": return py("secureboot2026.py", env=env)
    if t == "chromebook":
        m = clean_text(p.get("name"), 80)
        if not m: return py("chromeos.py", "guide", env=env)
        return py("chromeos.py", "make" if what == "fix" else "find", m, env=env)
    if t == "nopower": return py("revive.py", "nopower", *clean_text(p.get("name"), 80).split(), env=env)
    if t in ("revive", "louder", "morememory"): return py(t + ".py", *(["undo"] if what == "undo" else []), env=env)
    if t == "lifesupport": return py("lifesupport.py", *(["undo"] if what == "undo" else []), env=env)
    if t == "cardkeeper":
        if OS != "Linux": raise Nope("Card keeper runs on the Raspberry Pi or Linux computer whose card it protects. Run Unbrick there.")
        return py("cardkeeper.py", {"check": "status", "fix": "setup"}.get(what, "remove"), env=env)
    if t == "passwords": return py("passwordhelp.py", env=env)
    if t == "network": return py("netdoctor.py", env=env)
    if t == "slowpc": return py("slowpc.py", *(["undo"] if what == "undo" else []), env=env)
    if t == "diskspace": return py("diskspace.py", *(["undo"] if what == "undo" else []), env=env)
    if t == "peripherals": return py("peripherals.py", *(["undo"] if what == "undo" else []), env=env)
    if t == "audio": return py("audiodoctor.py", *(["undo"] if what == "undo" else []), env=env)
    if t == "touchboard":   # Check / Fix the touch link; Android = the panel's built-in Android over adb (IP optional; typing "reboot" or "clear com.app" is the yes for that action)
        w = clean_text(p.get("name"), 120).split()
        if what == "undo": return py("touchboard.py", "android", *[x for x in w if re.fullmatch(r"[\w.:]+", x)], env={**env, "MODE": "auto" if ("reboot" in w or "clear" in w) else "scan"})
        return py("touchboard.py", env={**env, "MODE": "auto" if what == "fix" else "scan"})
    if t == "formatter":   # Check lists removable disks; Plan is ALWAYS a dry run. Real formatting needs --apply and a typed name+size in a terminal.
        w = clean_text(p.get("name"), 120).split()
        if what == "check" or not w: return py("formatter.py", "list", env=env)
        if len(w) < 2 or not re.fullmatch(r"(/dev/)?[a-z]+\d*", w[0]) or not re.fullmatch(r"[a-z0-9]+", w[1].lower()):
            raise Nope("Type the disk and what to do, e.g.  disk4 exfat  or  disk4 camera MYCARD. Press Check for the list.")
        return py("formatter.py", "plan", w[0], w[1].lower(), *[x for x in w[2:3] if re.fullmatch(r"[A-Za-z0-9_-]{1,11}", x)], env=env)
    if t == "projector": return py("projector.py", env={**env, "MODE": "auto" if what == "fix" else "scan"})
    if t == "meetingroom": return py("meetingroom.py", *(["undo"] if what == "undo" else []), env={**env, "MODE": "auto" if what == "fix" else "scan"})
    if t == "bluetooth": return py("btdoctor.py", env=env)
    if t == "display": return py("displaydoctor.py", env={**env, "MODE": "scan"})
    if t == "browser": return py("browserreset.py", env={**env, "MODE": "scan"})
    if t == "battery": return py("batterydoctor.py", env={**env, "MODE": "scan"})
    if t == "startup":
        if what == "undo": return py("startupcleaner.py", "undo", env=env)
        n = clean_text(p.get("name"), 120)
        if what == "fix" and not n: raise Nope("Type part of the start-up item's name to switch off, e.g. zoom. Press Check to see the list.")
        return py("startupcleaner.py", env={**env, "STARTUP_NAME": n or ""})
    if t == "netdrivers": return py("netdrivers.py", env=env)
    if t == "drivers": return py("drivers.py", *(["undo"] if what == "undo" else []), env=env)
    if t == "backups":   # Check: are backups working; Fix: restore files whose name has the typed words (never overwrites); Undo: put restored copies in a trash folder
        w = clean_text(p.get("name"), 200)
        if what == "fix" and not w: raise Nope("Type part of the file name to get back from the backup, e.g. wedding speech.")
        return py("backups.py", *(["undo"] if what == "undo" else ["restore", w] if what == "fix" else []), env=env)
    if t == "phonebackups": return py("phonebackups.py", *(["undo"] if what == "undo" else []), env=env)
    if t == "car": return py("cardoctor.py", env=env)
    if t == "paperprinter": return py("paperprinter.py", *(["undo"] if what == "undo" else []), env=env)
    if t == "shield":
        if OS != "Windows": raise Nope("The Defender shield is for Windows. Macs and Linux get the behaviour guard under Live protection.")
        return ps("defender-shield.ps1", {"check": "status", "fix": "install"}.get(what, "uninstall"))[0], env, None
    if t == "scamcheck": return py("scamcheck.py", *(["undo"] if what == "undo" else ["--remote-off"] if what == "fix" else []), "--stick", STICK, env=env)
    if t == "diskhealth": return py("diskguard.py", "check", env=env)
    if t == "grab": return py("diskguard.py", "grab", env=env)
    if t == "encryption": return unlock_cmd(p, env) if what == "unlock" else py("encryption.py", "status", env=env)
    if t == "undo":
        if OS == "Windows": return ps("fixers/undo/undo.ps1", "-Command", {"check": "list", "fix": "auto"}.get(what, "undo"))[0], env, None
        if OS == "Darwin": return sh("fixers/undo/undo-mac.sh", *(["undo"] if what == "undo" else []), env=env)
        return sh("fixers/undo/undo-linux.sh", *({"check": ["list"], "undo": ["undo"]}.get(what, [])), env=env)
    if t == "apps":
        if OS == "Windows": return ps("fixers/apps/apps-windows.ps1", *(["-Undo", "last"] if what == "undo" else ["-Mode", mode]))
        return sh(per_os("fixers/apps/apps-linux.sh", "fixers/apps/apps-mac.sh", None), "undo" if what == "undo" else mode, env=env)
    if t == "hardware":
        if what == "undo": env["MODE"] = "auto"
        if OS == "Windows": return ps("fixers/gadgets/hwfix.ps1", *(["undo"] if what == "undo" else []))[0], env, None
        return sh("fixers/gadgets/hwfix.sh", "undo" if what == "undo" else "scan", env=env)
    if t == "gadgets": return py("fixers/gadgets/gadgets.py", env=env)
    if t == "selfhosted":
        if OS != "Linux": raise Nope("Home server fixes are for Linux servers and Raspberry Pis. Run Unbrick on that computer.")
        return py("fixers/selfhosted/selfhosted.py", *(["undo"] if what == "undo" else ["--mode", mode, "--stick", STICK, "check"]), env=env)
    if t == "brokenfiles":
        if what == "undo": return py("fixers/brokenfiles/fixfile.py", "--undo", env=env)      # whatever folder is chosen: takes away the copies the last run made
        f = str(p.get("folder") or "").strip()
        if f: return py("fixers/brokenfiles/fixfile.py", *(["--check"] if what == "check" else []), check_folder(f), env=env)
        return py("fixers/brokenfiles/fixfile.py", *(["--scan"] if what == "fix" else ["--check", user_home()]), env=env)
    if t == "deeprecover":
        a = ["--stick", STICK]
        for k in ("name", "type", "date"):
            v = clean_text(p.get(k), 120)
            if v: a += ["--" + k, v]
        if len(a) == 2: raise Nope("Type at least part of the file's name, or pick a kind of file, so Deep Recovery knows what to look for.")
        return py("deeprecover.py", *a, env=env)
    if t == "kindle": return py("devices/kindle.py", *(["onboard"] if what == "undo" else []), env={**env, "MODE": "auto"} if what == "undo" else env)
    if t == "phones":
        return py("phonereviver.py", "doctor", env={**env, "MODE": "scan"})      # looks and says the next step; fixing is the Phone reviver card
    if t == "explain": return py("explain.py", "--stick", STICK, env=env)
    if t == "fixhelper":
        q = clean_text(p.get("name"), 300)
        if not q: raise Nope("Type the problem in plain words first, e.g. 'laptop won't connect to Wi-Fi'.")
        return py("fixhelper.py", *(["--ai"] if what == "fix" else []), q, env=env)
    if t == "toolshop":   # check = list/search, fix = fetch, undo = open
        q = clean_text(p.get("name"), 120)
        if what == "check": return py("thirdparty.py", "list", *([q] if q else []), env=env)
        if not q: raise Nope("Type the tool's name (or what you need, e.g. 'battery health') first.")
        return py("thirdparty.py", "fetch" if what == "fix" else "run", q, env=env)
    if t == "kioskguard":   # check = status, fix = install, undo = remove (reverses every change)
        if OS != "Windows": raise Nope("Kiosk guardian runs on the Windows kiosk, signage or TV-display PC itself. Run Unbrick there.")
        if what == "check": return py("kioskguard.py", "status", env=env)
        if what == "undo": return py("kioskguard.py", "uninstall", env=env)
        a = clean_text(p.get("name"), 400)
        if not a: raise Nope("Type the kiosk app's .exe path (e.g. C:\\Kiosk\\app.exe) or its web address (https://...) first.")
        extra = (["--quiet"] if p.get("quiet") == "yes" else []) + (["--restart-time", "04:00"] if p.get("nightly") == "yes" else [])
        return py("kioskguard.py", "install", "--app", a, *extra, env=env)
    if t == "report": return py("report_html.py", env=env)
    if t == "usbguard": return py("badusb_guard.py", env=env)
    if t == "hwdetective": return py("hwdetective.py", env=env)
    if t == "outbreak":
        if what == "update": return py("outbreak.py", "update", env=env)
        rid = clean_text(p.get("name"), 80).strip().lower() or "matched"
        if not re.fullmatch(r"[a-z0-9-]{3,61}", rid): raise Nope("Type a recipe id from the list (or leave it empty).")
        if what == "fix": return py("outbreak.py", "fix", rid, "--confirm", "FIX", env=env)   # the page asked first
        if what == "undo": return py("outbreak.py", "undo", rid, env=env)
        return py("outbreak.py", "scan", env=env)
    if t == "bootloop": return py("bootloop.py", "backup" if what == "fix" else "doctor", env=env)
    if t == "phonereviver": return py("phonereviver.py", "undo" if what == "undo" else "doctor", env=env)
    if t == "disksurgeon":   # check explains, fix also tests every repair on a copy; writing needs --apply and a typed word in a terminal
        d = clean_text(p.get("name"), 300)
        d = "/dev/" + d if re.fullmatch(r"(disk\d+(s\d+)?|sd[a-z]+\d*|nvme\d+n\d+(p\d+)?|mmcblk\d+(p\d+)?|loop\d+(p\d+)?)", d) else expand(d)
        if not (re.fullmatch(r"/dev/[a-z0-9]+", d) and os.path.exists(d)) and not os.path.isfile(d): raise Nope("Type the disk (like /dev/sdb or disk4) or the path of a disk image.")
        return py("disksurgeon.py", d, env=env)
    if t == "bootdoctor":
        if OS != "Linux": raise Nope("Boot doctor repairs a computer that won't start: start that computer from the stick's rescue system and run it there.")
        return py("bootdoctor.py", "undo" if what == "undo" else "doctor", env=env)
    if t == "printer": return py("printerdoctor.py", *(["restore"] if what == "undo" else ["scan"]), env=env)
    if t == "bambu":   # Bambu Lab printer over the network; the access code goes on stdin, never the command line or env
        ip = clean_text(p.get("name"), 64)
        if ip and not re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", ip): raise Nope("Type the printer's IP address like 192.168.1.50, or leave it empty to search.")
        code = "".join(c for c in str(p.get("code") or "") if c.isalnum())[:32]
        e = {**env, "BAMBU_IP": ip, "BAMBU_CONFIRMED": "1" if what == "fix" and p.get("confirm") == "yes" else "0"}
        return py("bambudoctor.py", "scan", env=e, stdin=(code + "\n") if code else None)
    if t == "migrate": return py("migrate.py", *(["undo"] if what == "undo" else []), env=env)
    if t in ("tvrescue", "consolerescue", "biosrescue"):
        m = clean_text(p.get("name"), 120)
        return py(t + ".py", *(m.split() if m else []), env=env)
    if t == "consoles": return py("consoles.py", *(["undo"] if what == "undo" else []), env=env)
    if t == "fileopen":   # a typed file/folder, else Downloads; undo moves the copies it made to Quarantine/
        f = expand(clean_text(p.get("name"), 400))
        if f and not os.path.exists(f): raise Nope("Type the full path of a file or folder, like ~/Downloads or ~/Desktop/photo.jpg, or leave it empty for Downloads.")
        if not f and os.path.isdir(os.path.join(user_home(), "Downloads")): f = os.path.join(user_home(), "Downloads")
        return py("fileopen.py", *(["undo"] if what == "undo" else [f] if f else []), env=env)
    if t == "mcureviver": return py("mcureviver.py", *(["undo"] if what == "undo" else ["doctor"]), env=env)
    if t == "tinyos": return py("tinyos.py", *(["undo"] if what == "undo" else []), env=env)
    raise Nope("That button doesn't do anything on this computer.")

def build(action, p):
    """Turn a button press into a command, after checking its inputs. Raises Nope with a plain reason."""
    if action in ("auto", "scan"): return scan_cmd(action)
    if action in ("protect", "heal"):
        if OS == "Windows": raise Nope("Protect & heal runs on Mac, Linux and Raspberry Pi for now.")
        return sh("protect-heal.sh", action, check_folder(p.get("folder")))
    if action == "recover":
        if OS == "Windows": raise Nope("Recovering from Windows itself isn't ready yet. Restart the PC from the stick and use PhotoRec in Hiren's BootCD PE.")
        d = check_drive(p.get("drive"), "recover")
        return sh("recover.sh", env={"RS_DEV": d["dev"], "RS_QUERY": clean_text(p.get("query")), "RS_TYPES": check_types(p.get("types"))})
    if action == "live" and OS == "Windows":
        # Windows: switch on self-repair (SFC/DISM on a schedule and after crashes), then watch behaviour
        return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                "& '{}' install; & '{}' -Stick '{}'".format(*(x.replace("'", "''") for x in (need("selfheal-windows.ps1"), need("behaviour-windows.ps1"), STICK)))], None, None
    if action == "live":
        # Live protection = the repair watcher (Linux) plus the behaviour guard that catches new malware by what it does
        if OS == "Windows": return ps("behaviour-windows.ps1", "-Stick", STICK)
        if OS == "Darwin": return py("behaviour-mac.py", STICK)
        need("live.py"); beh = os.path.join(HERE, "behaviour.py")
        if not os.path.isfile(beh): return py("live.py", STICK)
        return ["bash", "-c", 'python3 "$1" watch & B=$!; trap "kill $B 2>/dev/null" EXIT; python3 "$2" "$3"', "live",
                beh, os.path.join(HERE, "live.py"), STICK], {"UNBRICK_STICK": STICK}, None
    if action == "activerepair":
        if OS != "Linux": raise Nope("ActiveRepair is for a Raspberry Pi or Linux server. Run Unbrick on that computer.")
        return sh("activerepair.sh", choice(p, "what", ("status", "on", "off"), "status"), clean_text(p.get("dest"), 300))
    if action == "migrate":
        if OS != "Linux": raise Nope("Live Migrate moves a running Raspberry Pi or Linux system. Run Unbrick on that computer.")
        d = check_drive(p.get("drive"), "erase")
        if str(p.get("confirm") or "").strip().upper() != "MIGRATE": raise Nope("Type MIGRATE in the box to confirm the drive may be erased.")
        return sh("live-migrate.sh", d["dev"], stdin="MIGRATE\nn\n")
    if action in ("guardian", "ransomware"):
        if OS != "Windows": raise Nope("That one is for Windows. On this computer use Guardian under Repair.")
        if action == "ransomware": return ps("ransomware.ps1", "-Mode", "ask")
        # {"action": "guardian", "what": "install" (when left out), "uninstall", "reconnect", or, for what Live protection froze or cut off,
        # "status", "network-on", "allow" with "name": the program's number as status shows it}
        what = choice(p, "what", ("install", "uninstall", "reconnect", "status", "network-on", "allow"), "install")
        if what == "allow":
            n = str(p.get("name") or "").strip()
            if not re.fullmatch("[0-9]{1,10}", n): raise Nope("Type the program's number, as Status shows it after the word process.")
            return ps("behaviour-windows.ps1", "allow", n)
        if what in ("status", "network-on"): return ps("behaviour-windows.ps1", what)
        # Both ask one question: may a program that was frozen as ransomware run again? No, unless the page sends "answer": "yes" with
        # reconnect. Offer that only after a reconnect without it has shown the program's name.
        return ps("guardian.ps1", what)[0], None, None if what == "install" else "y\n" if what == "reconnect" and p.get("answer") == "yes" else "n\n"
    if action == "guardian-unix":
        if OS == "Windows": raise Nope("On Windows, use the Guardian button under Repair.")
        return sh("guardian-unix.sh", choice(p, "what", ("install", "uninstall", "status"), "status"))
    if action == "servermode":
        if OS == "Windows": raise Nope("Server mode is for Mac, Linux and Raspberry Pi.")
        what = choice(p, "what", ("on", "off", "status", "confirm"), "status")      # "on": the button press is the yes
        return sh("servermode.sh", what, env={**os.environ, "MODE": "auto"} if what == "on" else None)
    if action == "selfcheck":
        # pressing Update is the yes: without it the updater on the sticks already out there changes nothing and ends as if all were well
        return check_cmd(*{"verify": ["verify"], "update": ["update", "--yes"]}[choice(p, "what", ("verify", "update"), "verify")]), None, None
    if action == "privacy":
        return py("privacy.py", "watch", env={"UNBRICK_STICK": STICK, "UNBRICK_APP_PID": str(os.getpid())})
    if action == "drivetools":
        sub = choice(p, "what", DRIVE_SUBS)
        need("drivetools.py")
        d = check_drive(p.get("drive"), "erase" if sub in DRIVE_RISKY else "read")
        if sub not in DRIVE_RISKY: return py("drivetools.py", sub, d["dev"])
        typed = str(p.get("confirm") or "").strip()
        if typed.lower() != d["confirm"].lower(): raise Nope(f"To be safe, type the drive's name exactly as shown: {d['confirm']}")
        # the person typed the name, so pass drivetools its own go-ahead flag (it still refuses the system disk and the stick)
        flag = ("--yes-fix-" if sub == "fixunreadable" else "--yes-erase-") + _dt_name(d["dev"])
        return py("drivetools.py", sub, d["dev"], flag, env={"UNBRICK_CONFIRM": d["confirm"]}, stdin=d["confirm"] + "\n")
    if action == "decrypt" and not p.get("encrypted"):
        # beginner path: no boxes filled -> unlock everything it can find, automatically
        return py("unlock.py", STICK, *homes())
    if action == "decrypt":
        a = ["--encrypted", check_file(p.get("encrypted"), "the locked file")]
        for k, what in (("original", "the original file"), ("binary", "the ransomware program")):
            f = check_file(p.get(k), what, optional=True)
            if f: a += [f"--{k}", f]
        if p.get("folder"):
            d = os.path.abspath(expand(p["folder"]))
            if not os.path.isdir(d): raise Nope("Couldn't find the folder to unlock. Check the spelling.")
            a += ["--decrypt-dir", d]
        return py("analyze-ransomware.py", *a)
    if action == "autostart":
        what = choice(p, "what", ("install", "uninstall", "status"), "status")
        if OS == "Windows": return ps("autostart-install.ps1", what, *(["-Yes"] if what != "status" else []))
        return sh("autostart-install.sh", what, *(["--yes"] if what != "status" else []))
    if action == "tool":
        t = choice(p, "id", TOOLS)
        if t == "settingsguide": return tool_cmd(t, choice(p, "what", ("open", "status")), p)
        return tool_cmd(t, choice(p, "what", ("check", "fix", "undo", "update") + (("unlock",) if t == "encryption" else ()), "check"), p)
    if action == "disks":
        if OS == "Windows": return ["powershell", "-NoProfile", "-Command", "Get-Disk | Format-Table -AutoSize; Get-Volume | Format-Table -AutoSize"], None, None
        return (["diskutil", "list"] if OS == "Darwin" else ["lsblk", "-o", "NAME,SIZE,FSTYPE,LABEL,MOUNTPOINT,MODEL"]), None, None
    raise Nope("That button doesn't do anything on this computer.")

# a line that means "something is still wrong" (the same words the scan scripts print)
# (old kernel-log lines are history, not a live problem, so they don't count: an unfinished disk repair does)
PROBLEM = re.compile(r"FOUND:|changed file|missing file|could not unlock|repair incomplete|WARNING: the virus scan|unpacked but not yet configured|could not restart|still differ", re.I)

# ---- turning raw errors into plain English ----
TOOL_ERR = re.compile(r"^(?:/\S*/)?[a-z][\w.+-]*(?:: line \d+)?: ")      # "bash: line 3: ...", "sudo: ...", "rm: ..."
ERR_WORDS = re.compile(r"command not found|no such file|permission denied|operation not permitted|not permitted|password is required|"
                       r"terminal is required|no tty present|read-only file system|no space left|resource busy|device busy|cannot |can't |"
                       r"error:|errno|unrecognized|invalid option|illegal option|syntax error|unbound variable|killed|segmentation fault|"
                       r"not a directory|is a directory|bad substitution|unexpected|unable to", re.I)
CRASH = re.compile(r"^(Killed|Segmentation fault|Bus error|Abort trap|Illegal instruction)\b")   # the shell's note when a program dies
GENERIC = "This step hit an unexpected problem and stopped. Try again; if it happens again, this tool may not work on this computer yet."

def plain(msg):
    """One raw error line -> one plain-English line with what to do next."""
    m = msg.lower()
    if "password is required" in m or "terminal is required" in m or "no tty present" in m or "sudo" in m and "not allowed" in m:
        return "Unbrick needs admin rights for this. Close Unbrick, open it again and enter your password when asked."
    if "command not found" in m or "modulenotfounderror" in m or "importerror" in m or "is not recognized as" in m:
        return "A program this step needs isn't installed on this computer, so it couldn't run."
    if "permission denied" in m or "not permitted" in m or "permissionerror" in m or "is denied" in m:
        return "The computer refused access to something this step needs. " + (
            "Open System Settings > Privacy & Security > Full Disk Access, switch on Unbrick, then try again." if OS == "Darwin" else
            "Close Unbrick, open it again as an administrator and try once more.")
    if "no space left" in m: return "A disk is full, so nothing more could be written. Free some space and try again."
    if "read-only file system" in m: return "The disk is read-only right now, so nothing could be written to it. Check its lock switch, or run Repair first."
    if "busy" in m: return "The drive is in use. Close any windows or programs using it, then try again."
    if "no such file" in m or "filenotfounderror" in m or "not a directory" in m or "cannot find path" in m or "does not exist" in m:
        return "Something this step needs wasn't found. Check the drive is still plugged in and try again."
    if "killed" in m or "memoryerror" in m: return "The computer ran low on memory and the step was stopped. Close other programs and try again."
    if "input/output error" in m or "i/o error" in m: return "The drive couldn't be read properly. It may be failing: copy off anything important first."
    if "keyboardinterrupt" in m or "broken pipe" in m: return ""
    if "invalid choice" in m or "unrecognized arguments" in m or "error: argument" in m or "the following arguments are required" in m:
        return "This tool didn't understand the request; the stick's tools may be out of step with the app. Try Settings > Check the stick > Update."
    return GENERIC

def from_program(s):
    """Is "word: ..." really a program complaining ("rm: ...", "x.sh: line 3: ...")? A tool's own "ok: ..." or "note: ..." is not."""
    w = s.split(":", 1)[0]
    return w.startswith("/") or bool(re.match(r"[^:]+: line \d+: ", s)) or w.endswith((".py", ".sh")) or w == "error" or bool(shutil.which(w))

# PowerShell's own errors: "Get-Item : Cannot find path ...", "At C:\x.ps1:12 char:5", "+ the code", "+ CategoryInfo ...", then a blank line
PS_MSG = re.compile(r"^(?:(?:Get|Set|New|Remove|Start|Stop|Restart|Add|Copy|Move|Rename|Test|Import|Export|Invoke|Enable|Disable|Register|Unregister|Repair|Clear|Out|Write|"
                    r"Update|Expand|Select|Checkpoint|Mount|Dismount|Resolve|Suspend|Resume|ConvertFrom|ConvertTo|Wait|Unblock)-\w+|[A-Za-z]:\\.*?\.ps1|powershell(?:\.exe)?) : ")
PS_AT = re.compile(r"\.ps1:\d+ .*\d$|^At line:\d+ char:\d+$")

class Cleaner:
    """Sits between a job's output and the page. Normal lines pass through untouched."""
    def __init__(self, q): self.q, self.tb, self.gap, self.said, self.last, self.ps, self.prev = q, False, False, set(), "", "", ""
    def say(self, text):
        if text and text not in self.said: self.said.add(text); self.q.put(text)
        if text: self.last = text
    def feed(self, line):
        s = line.strip()
        if self.gap and not s: return                                  # blank lines a traceback leaves behind
        self.gap = False
        if OS == "Windows":
            if self.ps and not s: self.ps = ""; return
            if PS_MSG.match(s): self.ps = "said"; self.say(plain(s)); return
            if PS_AT.search(s): self.ps = "at"; self.last = self.last or self.prev or GENERIC; return
            if self.ps == "said" or self.ps and (s.startswith("+") or line[:1] == " "): return       # the rest of its message, then its details
            self.ps = ""
        if s.startswith("Traceback (most recent call last)"): self.tb = True; return
        if s.startswith(("During handling of the above exception", "The above exception was the direct cause")): return
        if self.tb:
            if not s or line[:1] in (" ", "\t", "|", "+"): return      # the frames of the traceback
            self.tb = False; self.gap = True; self.say(plain(s)); return   # its last line: "SomeError: message"
        if s.lower().startswith("usage:"):
            self.say("This tool wasn't given what it needs. Go back a step, check your choices and try again."); return
        if s.startswith("sudo: unable to resolve host") or (TOOL_ERR.match(s) and ": warning: " in s.lower()): return   # harmless noise
        if CRASH.match(s): self.say(plain("killed") if s.startswith("Killed") else GENERIC); return
        if TOOL_ERR.match(s) and ERR_WORDS.search(s) and from_program(s): self.say(plain(s)); return
        self.prev = s or self.prev; self.q.put(line)

# ---- desktop scenes (Mac): the same moments the page animates, played on the real desktop by the 3D Stash ----
# Purely visual (pet/scenes.py only draws click-through windows). Off with Settings > Desktop animations.
SCENES = os.path.join(STICK, "pet", "scenes.py")
_UNLOCKED = re.compile(r"^unlocked '(.+?)'"); _NOTE = re.compile(r"^ransom note '(.+?)' removed")
_RECOVERED = re.compile(r"^\s*([\d.]+)%\s+(.+)$")
# a break-in stopped: the behaviour guards froze a program or locked the computer down, netguard cut one off the network
_INTRUDER = re.compile(r"^(?:FIXED froze '|ALERT LOCKDOWN:|ALERT tripwire fired|FIXED .+ is cut off the network|Cut off the network \(\d+\))")

def scenes_on():
    return OS == "Darwin" and os.path.isfile(SCENES) and load_settings().get("desktop_animations", True)

def play_scene(kind, *args):
    """Start one scene in the background as the person at the screen (the helper may be running as admin)."""
    if not scenes_on(): return
    try: cmd = [python(), SCENES, kind] + [str(a) for a in args]
    except Nope: return
    uid = os.environ.get("UNBRICK_UID")
    if os.geteuid() == 0 and uid: cmd = ["launchctl", "asuser", uid, "sudo", "-u", "#" + uid] + cmd
    try: subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, start_new_session=True)
    except OSError: pass


# ---- scene tester: play any desktop scene on demand (Settings > Test the animations) ----
PET = os.path.join(STICK, "pet")
def scene_tests():
    """name -> (label, command) for every scene that exists on this stick."""
    sample = [os.path.join(STICK, "README.md"), os.path.join(STICK, "brand", "unbrick-icon-1024.png"), os.path.join(STICK, "Guide", "Old-Mac.md")]
    t = {"popups": ("Fake pop-ups knocked away", [SCENES, "popups", "4"]),
         "recover": ("Files recovered", [SCENES, "recover"] + [f for f in sample if os.path.isfile(f)]),
         "unlock": ("Locked files unlocked", [SCENES, "unlock", "Holiday photo.jpg", "Tax return 2026.pdf", "--note", "HOW_TO_DECRYPT.txt"]),
         "wifi": ("Wi-Fi kicked off (Wi-Fi goes off for ~10 s)", [os.path.join(PET, "stashpet.py"), os.path.join(PET, "frames"), "--demo"]),
         "intruder": ("Break-in sent away (storm and clap)", [SCENES, "intruder"]),
         "fight": ("Water fight with the robot wolf", [os.path.join(PET, "fightpet.py")]),
         "f1": ("Fast again (F1 car)", [os.path.join(PET, "f1scene.py")])}
    have = lambda c: os.path.isfile(c[0]) and (c[0] != SCENES or c[1] in open(SCENES, encoding="utf-8", errors="ignore").read())
    return {k: v for k, v in t.items() if have(v[1])}

def scene_watch(job, line):
    """Note the lines the page's animations react to; they play when the job ends. Fake pop-ups never play by themselves:
    out of the blue they look like the scam they make fun of. Settings > Test the animations still has them."""
    if OS != "Darwin": return
    s = line.strip(); j = JOBS.get(job)
    if j is None: return
    sc = j.setdefault("scenes", {"unlocked": [], "notes": [], "recovered": []})
    if not sc.get("intruder") and _INTRUDER.match(s):        # plays at once, once per job
        sc["intruder"] = True; threading.Thread(target=play_scene, args=("intruder",), daemon=True).start(); return
    if (m := _UNLOCKED.match(s)): sc["unlocked"].append(m.group(1)); return
    if (m := _NOTE.match(s)): sc["notes"].append(m.group(1)); return
    if (m := _RECOVERED.match(s)): sc["recovered"].append(m.group(2).strip())

def scenes_after(job, action):
    sc = (JOBS.get(job) or {}).get("scenes")
    if not sc: return
    def go():
        if sc["unlocked"] or sc["notes"]:
            args = sc["unlocked"][:8] + sum((["--note", n] for n in sc["notes"][:4]), [])
            play_scene("unlock", *args)
        if action == "recover" and sc["recovered"]: play_scene("recover", *sc["recovered"][:8])
    threading.Thread(target=go, daemon=True).start()

def family(pid):
    """A program and everything started from it, however deep (Mac and Linux)."""
    kids = {}
    try: rows = subprocess.run(["ps", "-A", "-o", "pid=", "-o", "ppid="], capture_output=True, text=True, timeout=10).stdout.splitlines()
    except (OSError, subprocess.SubprocessError): rows = []
    for r in rows:
        f = r.split()
        if len(f) == 2 and f[0].isdigit() and f[1].isdigit(): kids.setdefault(int(f[1]), []).append(int(f[0]))
    out = [pid]
    for x in out: out += [k for k in kids.get(x, []) if k not in out]
    return out

def stop_job(j):
    """Ask the running step AND the programs it started to stop. Ending only the script would leave them working unseen, and its
    process group isn't enough: a scan with a time limit (clamscan, photorec) runs in a group of its own, and the script waits for it."""
    j["stopped"] = True; p = j.get("proc")
    if not p or p.poll() is not None: return
    try:
        if OS == "Windows":     # ending a program there leaves its children running: name the whole family
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True, timeout=15)
            if p.poll() is None: p.terminate()
            return
        for _ in range(3):      # again when a new step had just begun
            who = [str(x) for x in family(p.pid)]
            if j.get("sudo"): subprocess.run(["sudo", "-n", "kill", "-TERM", "--", f"-{p.pid}", *who[1:]], capture_output=True, timeout=10)
            else:
                for f, x in [(os.killpg, p.pid)] + [(os.kill, int(x)) for x in who[1:]]:
                    try: f(x, signal.SIGTERM)
                    except OSError: pass
            for _ in range(10):
                if p.poll() is not None: return
                time.sleep(0.1)
    except (OSError, subprocess.SubprocessError): pass

@atexit.register
def stop_all():
    """Unbrick is closing: nothing it started may go on unseen."""
    for j in list(JOBS.values()):
        if not j["done"]: stop_job(j)
    p = HEAL.get("proc")        # reads the whole stick: it would keep the stick from being ejected (each file it mends is swapped in whole)
    if p and p.poll() is None: p.terminate()

def output(p):
    """A job's lines until it ends. A program it opened for the person (Toolshop's Open) can hold the line open long after."""
    got = queue.Queue(); quiet = 0
    def pump():
        try:
            with p.stdout:
                for line in p.stdout: got.put(line)        # keeps reading: that program would stop if nobody took its messages
        except (OSError, ValueError): pass
        got.put(None)
    threading.Thread(target=pump, daemon=True).start()
    while True:
        try: line = got.get(timeout=0.5)
        except queue.Empty:
            quiet = 0 if p.poll() is None else quiet + 1
            if quiet > 3: return
            continue
        if line is None: return
        quiet = 0; yield line

def run_once(job, cmd, env, stdin):
    """Run one command, streaming cleaned lines to the page. Returns (exit code, problems seen, last plain error)."""
    j = JOBS[job]; q = j["q"]; problems = 0; clean = Cleaner(q); j["lines"] = 0
    if j.get("stopped"): return 130, 0, ""
    env = dict(env or {}, PYTHONUNBUFFERED="1", UNBRICK_HOME=user_home())     # lines show as they are printed, and aren't lost on Stop
    if user_id(): env["UNBRICK_UID"] = user_id()
    if cmd[0] == PY:
        env["PYTHONIOENCODING"] = "utf-8:replace"          # a file name in another alphabet must not crash the tool
        if OS == "Darwin" and os.path.isfile("/etc/ssl/cert.pem"): env["SSL_CERT_FILE"] = "/etc/ssl/cert.pem"   # Python for Mac brings no certificates
    e = dict(os.environ, **env); enc = "oem" if OS == "Windows" and cmd[0] == "powershell" else "utf-8" if OS != "Windows" or cmd[0] == PY else None
    # dev mode on Mac/Linux: the launcher asked for the password once (sudo -v); keep_sudo keeps it fresh
    admin = cmd[0] == "bash" or (cmd[0] == PY and len(cmd) > 1 and os.path.basename(cmd[1]) in ADMIN_PY)
    if OS != "Windows" and os.geteuid() != 0 and admin and shutil.which("sudo"):
        if cmd[0] == PY:
            try: cmd = [admin_python(), *cmd[1:]]
            except Nope as ex: clean.say(str(ex)); return 1, 0, clean.last
        cmd = ["sudo", "-n", "env"] + [f"{k}={v}" for k, v in env.items()] + cmd; j["sudo"] = True
    else: j["sudo"] = False
    # its own process group, so Stop reaches everything it started (sudo keeps our session: its saved password belongs to it)
    grp = {} if OS == "Windows" else {"preexec_fn": os.setpgrp} if j["sudo"] else {"start_new_session": True}
    if OS == "Windows" and cmd[0] == PY and not (getattr(sys, "frozen", False) and PY == sys.executable): cmd = [PY, "-c", RUN, *cmd[1:]]
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.PIPE if stdin else subprocess.DEVNULL,
                             env=e, cwd=next((d for d in (HERE, STICK) if os.path.isdir(d)), None), bufsize=1, encoding=enc, text=True, errors="replace", **grp)
        j["proc"] = p
        if j.get("stopped"): stop_job(j)                  # Stop was pressed while it was starting
        if stdin:
            try: p.stdin.write(stdin.pop() if isinstance(stdin, list) else stdin); p.stdin.close()      # a key comes in a list: taken out here, used once, kept nowhere
            except (OSError, UnicodeError): pass                      # the tool didn't want any input
        for line in output(p):
            line = line.rstrip("\n")
            if line.strip(): j["lines"] += 1
            if PROBLEM.search(line): problems += 1
            scene_watch(job, line)
            clean.feed(line)
        rc = p.wait()
    except FileNotFoundError:
        clean.say("A program this step needs isn't installed on this computer, so it couldn't run."); rc = 127
    except Exception as ex:
        clean.say(plain(f"{type(ex).__name__}: {ex}") or GENERIC); rc = 1
    return rc, problems, clean.last

FAIL = "It stopped before finishing. The lines above show how far it got. Try again, or use Check only to look without changing anything."
LOOK = "It ended with something that needs you. Read the lines above to see what."
NOCHECK = (("backups.py", 3), ("privacy.py", 2), ("diskguard.py", 4))     # these tools' own way of saying "I couldn't check"
CANTCHECK = "Unbrick couldn't check this, so it can't say whether anything is wrong. The lines above say why."
UNLOCKED = "Unlocked. You can check or repair it now. It locks again when the computer is switched off."
NOTLOCKED = "The key wasn't used: that disk isn't locked, or isn't a kind Unbrick knows."
LOCKED = "The disk is still locked and nothing on it was changed. The line above says why."
DEFS = "The stick's own files are up to date. Only the virus definitions couldn't be refreshed: the line above says why. Try Update again later."
NOVERIFY = "The repair ran, but the check afterwards didn't finish, so Unbrick can't say whether everything is fixed. Run Check only to find out."

def run(job, cmd, env, stdin, action=""):
    """'auto' doesn't stop at one pass: repair, look again, repair whatever came back, up to 3 rounds,
    then a final look that changes nothing. Markers in [[...]] drive the app's narration, not the log.
    Whatever happens, the job ends with a plain line, never a crash."""
    q = JOBS[job]["q"]; rc = 1; mine = action == "selfcheck"
    if mine and not STICK_FILES.acquire(blocking=False): q.put("Waiting for the stick's own file check to finish first..."); STICK_FILES.acquire()
    try:
        if action != "auto" or RESCUE:      # the offline repair does its own checking: one pass
            rc, _, last = run_once(job, cmd, env, stdin)
            if JOBS[job].get("stopped"): return
            if "--key-stdin" in cmd and rc in (0, 10, 11):      # encryption.py: 11 unlocked, 0 nothing to unlock, 10 still locked (its last line says why)
                q.put({11: UNLOCKED, 0: NOTLOCKED}.get(rc) or f"[[look {LOCKED}]]"); rc = 10 if rc == 10 else 0
            elif (os.path.basename(cmd[1]), rc) in NOCHECK and not last: q.put(f"[[nocheck {CANTCHECK}]]")
            elif mine and rc == 1 and cmd[2:3] == ["update"] and not last: q.put(f"[[look {DEFS}]]")
            elif rc in (1, 2, 3) and not last and JOBS[job]["lines"] and action not in ("auto", "scan", "live", "autostart"):
                q.put(f"[[look {LOOK}]]")   # the tools end with 1 to 3 when they found something: that isn't "stopped before finishing"
            elif rc != 0:
                q.put("[[fail It didn't finish. The reason is above.]]" if action == "autostart" else f"[[fail {last or FAIL}]]")
            return
        rc = 0; found = still = 1; last = ""
        for n in range(1, 4):
            q.put(f"[[pass {n}]]")
            rc, found, last = run_once(job, cmd, env, stdin)
            if JOBS[job].get("stopped") or (rc != 0 and found == 0): break     # it broke off: that is no "all clear"
            q.put(f"[[pass-result {n} {found}]]")
            if found == 0: break
            vcmd, venv, _ = scan_cmd("scan")          # look again without changing anything
            q.put("[[verify]]")
            rc, still, last = run_once(job, vcmd, venv, None)
            if JOBS[job].get("stopped"): break            # never start another repair after Stop
            if rc != 0: last = NOVERIFY; break
            q.put(f"[[verify-result {still}]]")
            if still == 0 or still >= found: break       # all clear, or a round that put nothing right: another one won't either
        # healthy now? use the moment to store what a future disaster would need (Linux/Pi and Mac)
        prep = os.path.join(HERE, {"Linux": "prepare.sh", "Darwin": "prepare-mac.sh"}.get(OS, "-"))
        if rc == 0 and not JOBS[job].get("stopped") and (found == 0 or still == 0) and os.path.isfile(prep):
            q.put("[[prepare]]")
            run_once(job, ["bash", prep], env, None)
        if rc != 0 and not JOBS[job].get("stopped"): q.put(f"[[fail {last or FAIL}]]")
        elif rc == 0: q.put("[[finished]]")
    except Nope as ex:
        q.put(f"[[fail {ex}]]"); rc = 1
    except Exception:
        q.put(f"[[fail {GENERIC}]]"); rc = 1
    finally:
        if mine: STICK_FILES.release()
        JOBS[job].update(done=True, rc=rc); q.put(None)
        try: scenes_after(job, action)
        except Exception: pass

def _whole_disk_of(path):
    """The device of the disk holding a folder (used to mark the Unbrick stick in the drive picker)."""
    try:
        if OS == "Darwin":
            src = subprocess.run(["df", path], capture_output=True, text=True, timeout=10).stdout.splitlines()[-1].split()[0]
            m = re.match(r"/dev/(disk\d+)", src); return "/dev/" + m.group(1) if m else None
        if OS == "Linux":
            src = subprocess.run(["findmnt", "-n", "-o", "SOURCE", "-T", path], capture_output=True, text=True, timeout=10).stdout.strip().split("[")[0]
            up = subprocess.run(["lsblk", "-n", "-s", "-r", "-p", "-o", "NAME,TYPE", src], capture_output=True, text=True, timeout=10).stdout.splitlines()
            return next((l.split()[0] for l in up if l.endswith(" disk")), src or None)
    except Exception:
        return None
    return None

def _dt_name(dev):
    """drivetools.py's short name for a drive (sdb, disk4, disk2): what its --yes-erase-<name> flag must say."""
    m = re.search(r"PhysicalDrive(\d+)$", dev or "", re.I)
    if m: return "disk" + m.group(1)
    return re.sub(r"^r(?=disk\d)", "", os.path.basename(dev or "")).lower()

def _names(labels):
    """The names people gave the parts of a drive, once each. The small EFI part nobody named only counts when there is nothing else."""
    n = list(dict.fromkeys(x.strip() for x in labels if x and x.strip())); return ", ".join([x for x in n if x != "EFI"] or n)

def _confirm_word(name, dev):
    """What the person types to confirm a risky drive job: the drive's first name, or its device name."""
    n = (name or "").split(",")[0].strip()
    if not n or n == "Unnamed" or len(n) > 32 or not n.isprintable(): n = re.split(r"[\\/]", dev)[-1]
    return n

def _under(node):
    """A disk from lsblk -J and everything on it, at any depth (partitions, encrypted volumes, LVM, RAID)."""
    yield node
    for c in node.get("children") or []: yield from _under(c)

def drives():
    """Every disk in plain words for the drive picker: what it is, its name, size, where it's plugged in."""
    out = []
    def gb(b):
        b = float(b or 0); return f"{b/1e12:.1f} TB" if b >= 1e12 else (f"{b/1e9:.0f} GB" if b >= 1e9 else f"{b/1e6:.0f} MB")
    try:
        if OS == "Darwin":
            dt = as_module(need("drivetools.py")); disks = dt.mac_disks()      # knows the volumes inside an APFS disk, and which disk this Mac runs from
            if not disks: raise OSError("diskutil gave no answer")
            for d in disks:
                if d.bus == "virtual": continue
                inside = d.extra["info"].get("Internal", True); ext = not inside or d.bus == "sd"     # a card in the Mac's own slot also calls itself internal
                out.append({"dev": d.node, "name": _names([v.get("label") for v in dt.open_up(d.parts)] + [d.whole_label]) or d.model or "Unnamed",
                            "kind": ("SD card" if d.bus == "sd" or re.search(r"\bSD", d.model) else "USB drive") if ext else "This computer's own disk",
                            "size": gb(d.size), "model": d.model, "external": ext, "stick": d.stick,
                            "system": d.system or inside and any(p.get("apfs") or str(p.get("fs")).startswith(("APFS", "Apple_")) for p in d.parts)})
        elif OS == "Linux":
            j = json.loads(subprocess.run(["lsblk", "-J", "-b", "-o", "NAME,SIZE,MODEL,TRAN,RM,TYPE,VENDOR,LABEL,MOUNTPOINT,FSTYPE"], capture_output=True, text=True, timeout=30).stdout)
            root = subprocess.run(["findmnt", "-n", "-o", "SOURCE", "/"], capture_output=True, text=True, timeout=10).stdout.strip()
            for d in j.get("blockdevices", []):
                if d.get("type") != "disk" or d["name"].startswith("zram"): continue
                dev = "/dev/" + d["name"]; ext = d.get("tran") == "usb" or str(d.get("rm")) in ("1", "True")
                on = list(_under(d))
                # in use by the running system, also through LVM, encryption or RAID (where "/" isn't on a name like sda2)
                live = any(x.get("mountpoint") in ("/", "/boot", "/boot/efi", "/usr", "/var", "/home", "[SWAP]") for x in on) or \
                    (not root.startswith("/") and any(x.get("fstype") == "zfs_member" for x in on)) or root.startswith(dev)
                if d["name"].startswith("mmcblk") and not live:      # a card in a laptop's own slot isn't marked removable, built-in memory looks the same
                    try:
                        with open(f"/sys/block/{d['name']}/device/type") as f: ext = ext or f.read().strip() == "SD"
                    except OSError: pass
                out.append({"dev": dev, "name": _names([x.get("label") for x in on]) or (d.get("model") or "Unnamed").strip(),
                            "kind": ("SD card" if d["name"].startswith("mmcblk") else "USB drive") if ext else "This computer's own disk",
                            "size": gb(d.get("size")), "model": " ".join(filter(None, [(d.get("vendor") or "").strip(), (d.get("model") or "").strip()])),
                            "external": ext, "system": live})
        else:
            letter = os.path.splitdrive(os.path.abspath(STICK))[0].rstrip(":")
            mine = f"(Get-Partition -DriveLetter {letter} -ErrorAction SilentlyContinue).DiskNumber" if re.fullmatch("[A-Za-z]", letter) else "$null"
            ps = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; $mine=" + mine + "; Get-Disk | ForEach-Object { $d=$_; [pscustomobject]@{n=$d.Number; size=$d.Size; model=$d.FriendlyName; bus=[string]$d.BusType; "
                  "boot=($d.IsBoot -or $d.IsSystem); mine=($null -ne $mine -and $d.Number -eq $mine); vols=((Get-Partition -DiskNumber $d.Number -ErrorAction SilentlyContinue | Get-Volume -ErrorAction SilentlyContinue | "
                  "ForEach-Object { if($_.FileSystemLabel){$_.FileSystemLabel}else{$_.DriveLetter} }) -join ', ')} } | ConvertTo-Json")
            j = json.loads(subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, encoding="utf-8-sig", errors="replace", timeout=60).stdout or "[]")
            for d in (j if isinstance(j, list) else [j]):
                ext = d.get("bus") in ("USB", "SD", "MMC")
                out.append({"dev": f"\\\\.\\PhysicalDrive{d['n']}", "name": d.get("vols") or d.get("model") or "Unnamed",
                            "kind": ("SD card" if d.get("bus") in ("SD", "MMC") else "USB drive") if ext else "This computer's own disk",
                            "size": gb(d.get("size")), "model": d.get("model", ""), "external": ext, "system": bool(d.get("boot")), "stick": bool(d.get("mine"))})
    except Exception:
        return [{"error": "Couldn't list the drives on this computer just now. Unplug and replug the drive, then press Refresh."}]
    mine = None if OS == "Windows" else _whole_disk_of(STICK)     # Windows said so itself, above
    for d in out:
        d["stick"] = d.get("stick") or bool(mine) and d["dev"] == mine
        if d["stick"]: d["kind"] = "The Unbrick stick"
        d["confirm"] = _confirm_word(d["name"], d["dev"])
    return sorted(out, key=lambda d: (not d.get("external", False), d.get("stick", False), d.get("dev", "")))

# ---- folders for Protect & heal: common ones as cards, plus a simple browser so nobody types a path ----
def user_home():
    """The home folder of the person at the screen, also when Unbrick itself runs as admin (whose "~" is somewhere else)."""
    h = os.environ.get("UNBRICK_USER_HOME") or os.environ.get("USERPROFILE")
    if not h and OS != "Windows" and os.geteuid() == 0 and os.environ.get("SUDO_USER"): h = os.path.expanduser("~" + os.environ["SUDO_USER"])
    return h if h and not h.startswith("~") else os.path.expanduser("~")

def user_id():
    """That person's user number, for giving files back to them. None on Windows."""
    if OS == "Windows": return None
    return os.environ.get("UNBRICK_UID") or (os.environ.get("SUDO_UID") if os.geteuid() == 0 else None) or str(os.getuid())

def folders():
    h = user_home(); out = []
    for label, sub in (("Documents", "Documents"), ("Desktop", "Desktop"), ("Pictures", "Pictures"), ("Home folder", "")):
        p = os.path.join(h, sub) if sub else h
        if os.path.isdir(p): out.append({"label": label, "path": p})
    return out

def browse(path):
    path = os.path.abspath(expand(path) or user_home())
    if not os.path.isdir(path): return {"error": "That folder isn't there any more.", "path": user_home(), "dirs": []}
    parent = os.path.dirname(path); parent = parent if parent != path else None
    try:
        names = sorted((n for n in os.listdir(path) if not n.startswith((".", "$")) and os.path.isdir(os.path.join(path, n))), key=str.lower)
    except OSError:
        return {"error": "This computer won't let Unbrick look inside that folder. Pick another one.", "path": path, "parent": parent, "dirs": []}
    return {"path": path, "parent": parent, "dirs": names[:400]}

# ---- settings, kept on the stick so they travel with it ----
SETTINGS = os.path.join(STICK, "settings.json")
DEFAULTS = {"live_at_startup": False, "server_mode": False, "desktop_animations": True, "toured": False, "auto_repair": True}

def _read_settings_file():
    try:
        with open(SETTINGS, encoding="utf-8") as f: d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}

def load_settings():
    d = _read_settings_file(); s = dict(DEFAULTS)
    s.update({k: d[k] for k in DEFAULTS if isinstance(d.get(k), type(DEFAULTS[k]))})
    return s

def save_settings(changes):
    if not isinstance(changes, dict): raise Nope("Those settings couldn't be read. Try again.")
    d = _read_settings_file()                   # keep keys other tools may have stored
    for k, val in changes.items():
        if k in DEFAULTS and isinstance(val, type(DEFAULTS[k])): d[k] = val
    tmp = SETTINGS + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f: json.dump(d, f, indent=2); f.write("\n")
        os.replace(tmp, SETTINGS)
        uid = os.environ.get("UNBRICK_UID")
        if uid and hasattr(os, "chown"):
            try: os.chown(SETTINGS, int(uid), -1)
            except (OSError, ValueError): pass
    except OSError:
        raise Nope("Couldn't save settings: the stick may be full or locked. Check its lock switch and try again.")
    return load_settings()

def capabilities():
    """What this computer and this stick can do, so the page can label tools that aren't here yet."""
    has = lambda f: os.path.isfile(os.path.join(HERE, f))
    nix = OS != "Windows"
    return {"os": OS, "live": has({"Darwin": "behaviour-mac.py", "Windows": "behaviour-windows.ps1"}.get(OS, "live.py")), "migrate": OS == "Linux", "recover": nix, "protect": nix,
            "drivetools": has("drivetools.py"), "guardian_unix": nix and has("guardian-unix.sh"),
            "selfcheck": has("selfcheck.py"), "privacy": has("privacy.py"), "servermode": nix and has("servermode.sh"),
            "scenes": OS == "Darwin" and os.path.isfile(SCENES), "settingsguide": OS != "Linux" and has("settingsguide.py")}

def facts():
    """Real numbers about this computer for the overview screen. Anything that can't be read is left out."""
    import socket
    f = {"name": socket.gethostname().split(".")[0], "os": {"Darwin": "macOS"}.get(OS, OS)}
    try:
        f["os_version"] = platform.mac_ver()[0] if OS == "Darwin" else (platform.version() if OS == "Windows" else
                          next((l.split("=", 1)[1].strip().strip('"') for l in open("/etc/os-release") if l.startswith("PRETTY_NAME=")), platform.release()))
    except Exception: pass
    try:   # the last outbreak scan, for the main screen
        o = json.load(open(os.path.join(STICK, "Reports", "outbreak-last.json")))
        f["outbreak"] = "; ".join(m["title"] for m in o.get("matches", [])[:3]) or None
    except Exception: pass
    try:
        du = shutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\" if OS == "Windows" else "/")
        f["disk_free_gb"] = round(du.free / 1e9, 1); f["disk_total_gb"] = round(du.total / 1e9, 1)
    except Exception: pass
    try:
        if OS == "Linux": up = float(open("/proc/uptime").read().split()[0])
        elif OS == "Darwin": up = time.time() - int(subprocess.run(["sysctl", "-n", "kern.boottime"], capture_output=True, text=True).stdout.split("sec = ")[1].split(",")[0])
        else:
            import ctypes; up = ctypes.windll.kernel32.GetTickCount64() / 1000
        f["uptime_h"] = round(up / 3600, 1)
    except Exception: pass
    try:
        def count(path, pred=lambda n: True):
            p = os.path.join(STICK, path); return sum(1 for n in os.listdir(p) if pred(n)) if os.path.isdir(p) else 0
        f["reports"] = count("Reports", lambda n: n.endswith(".txt") and "-ai" not in n)
        f["quarantined"] = sum(len(fs) for _, _, fs in os.walk(os.path.join(STICK, "Quarantine")) if fs) if os.path.isdir(os.path.join(STICK, "Quarantine")) else 0
        f["protected"] = count("Protected", lambda n: not n.startswith("."))
        f["learned"] = sum(1 for _ in open(os.path.join(STICK, "Learned", "cases.jsonl"))) if os.path.isfile(os.path.join(STICK, "Learned", "cases.jsonl")) else 0
        rs = sorted(n for n in os.listdir(os.path.join(STICK, "Reports")) if n.endswith(".txt") and "-ai" not in n) if os.path.isdir(os.path.join(STICK, "Reports")) else []
        mine = [n for n in rs if re.match(re.escape(f["name"]) + r"-\d{4}-", n)]   # "pi" is not "pi4"
        if mine:
            last = open(os.path.join(STICK, "Reports", mine[-1]), encoding="utf-8", errors="replace").read()
            f["last_check"] = mine[-1][len(f["name"]) + 1:-4].replace("_", " ")
            f["last_found"] = sum(1 for l in last.splitlines() if any(k in l for k in ("FOUND:", "WARNING", "changed file", "missing file", "still failing", "EXT4-fs error")))
    except Exception: pass
    f["guardian"] = os.path.isdir(os.path.join(os.environ.get("ProgramData", ""), "RepairStickGuardian")) if OS == "Windows" else None
    f["activerepair"] = os.path.isfile("/etc/activerepair.conf") if OS == "Linux" else None
    return f

class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def ok(self, body, ctype="application/json"):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(200); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff"); self.send_header("Cross-Origin-Resource-Policy", "same-origin")     # no website may load any of this
        self.end_headers(); self.wfile.write(b)
    def js(self, obj): self.ok(json.dumps(obj))
    def oops(self):
        """Any unexpected failure while answering the page: a plain JSON line, never a Python error page."""
        import traceback; tb = traceback.format_exc()
        try:
            with open(os.path.join(tempfile_dir(), "unbrick-error.log"), "a") as f: f.write(tb + "\n")
        except Exception: pass
        ex = sys.exc_info()[1]; why = f" ({type(ex).__name__}: {str(ex)[:200]})" if ex else ""
        try: self.js({"error": "Something went wrong inside Unbrick" + why + ". Try again; if it keeps happening, close Unbrick and open it again."})
        except Exception: pass
    def do_GET(self):
        try: self._get()
        except (BrokenPipeError, ConnectionResetError): pass      # the page went away mid-answer
        except Nope as ex: self.js({"error": str(ex)})
        except Exception: self.oops()
    def do_POST(self):
        try: self._post()
        except (BrokenPipeError, ConnectionResetError): pass
        except Nope as ex: self.js({"error": str(ex)})
        except Exception: self.oops()
    def stash_file(self, name):
        kind = {"js": "text/javascript; charset=utf-8", "json": "application/json", "jpg": "image/jpeg"}.get(name.rsplit(".", 1)[1], "image/" + name.rsplit(".", 1)[1])
        try:
            with open(os.path.join(HERE, *name.split("/")), "rb") as f: body = f.read()
        except OSError: self.send_error(404); return
        self.ok(body, kind)
    def _get(self):
        u = urllib.parse.urlparse(self.path); qs = dict(urllib.parse.parse_qsl(u.query))
        m = re.fullmatch(r"/(stash\.js|stash/[\w-]+(?:\.[\w-]+)*\.(?:js|json|png|jpg|webp))", u.path)
        if m: self.stash_file(m.group(1)); return      # Stash and his pictures: the same for everyone, so the page needs no key to load them
        if qs.get("t") != TOKEN: self.send_error(403); return
        if u.path == "/":
            html = page_file()
            if not html:
                own = bundled("selfcheck.py"); there = os.path.isdir(HERE) or own and as_module(own).stick_at(STICK)
                self.ok((MEND if there else PLUGIN).replace("__TOKEN__", TOKEN), "text/html; charset=utf-8"); return
            html = html.replace("__TOKEN__", TOKEN).replace("__OS__", {"Darwin": "macOS"}.get(OS, OS))
            html = html.replace("__RESCUE__", "1" if RESCUE else "")
            self.ok(html, "text/html; charset=utf-8")
            if not HEAL["started"]:      # it reads the whole stick, so let the page have the stick to itself for its first seconds
                HEAL["started"] = True; t = threading.Timer(4, heal_stick); t.daemon = True; t.start()
            if os.environ.get("UNBRICK_SHOWN"):   # tells the rescue system's start-up that the screen is showing
                try: open(os.environ["UNBRICK_SHOWN"], "w").close()
                except OSError: pass
        elif u.path == "/wifi":
            self.js(wifi_list())
        elif u.path == "/desktop":
            self.js(desktop_status())
        elif u.path == "/drives":
            self.js(drives())
        elif u.path == "/folders":
            self.js(folders())
        elif u.path == "/browse":
            self.js(browse(qs.get("path")))
        elif u.path == "/settings":
            self.js({"settings": load_settings(), "can": capabilities()})
        elif u.path == "/privacy":
            self.js(as_module(need("privacy.py")).facts())       # what Unbrick contacts, reads and keeps
        elif u.path == "/info":
            self.js(facts())
        elif u.path == "/busy":      # the window asks before it closes; watching and showing the way can end at any time
            self.js({"busy": any(not j["done"] and j.get("name") not in ("live", "settingsguide") for j in list(JOBS.values()))})
        elif u.path == "/heal":
            self.js({"done": HEAL["done"], "damaged": HEAL["damaged"]})
        elif u.path == "/update-check":
            # the stick update service: is there a newer signed release? (never installs anything by itself)
            try:
                r = subprocess.run(check_cmd("update", "--check"),
                                   capture_output=True, text=True, timeout=20)
                m = re.search(r"UPDATE AVAILABLE (\S+)", r.stdout or "")
                self.js({"available": m.group(1) if m else None})
            except Exception: self.js({"available": None})
        elif u.path == "/stash":
            # Stash animation frames for the setup screen: /stash?set=run -> frame count, &n=3 -> that frame
            st = qs.get("set", ""); d = os.path.join(STICK, "pet", "fight", "s_" + st)
            if not re.fullmatch(r"[a-z]{2,12}", st) or not os.path.isdir(d): self.js({"n": 0}); return
            fs = sorted(f for f in os.listdir(d) if f.endswith(".png") and not f.startswith("."))
            if "n" not in qs: self.js({"n": len(fs)}); return
            i = int(qs["n"]) if qs["n"].isdigit() else -1
            if 0 <= i < len(fs): self.ok(open(os.path.join(d, fs[i]), "rb").read(), "image/png")
            else: self.send_error(404)
        elif u.path in ("/logo.svg", "/logo.png"):
            f = os.path.join(STICK, "brand", "unbrick-icon-1024.png")
            if os.path.isfile(f): self.ok(open(f, "rb").read(), "image/png")
            else: self.send_error(404)
        elif u.path == "/reports":
            d = os.path.join(STICK, "Reports"); fs = sorted((f for f in os.listdir(d) if f.endswith(".txt")), reverse=True) if os.path.isdir(d) else []
            self.js(fs[:30])
        elif u.path == "/report":
            f = os.path.join(STICK, "Reports", os.path.basename(qs.get("f", "")))
            self.ok(open(f, encoding="utf-8", errors="replace").read() if os.path.isfile(f) else "That report isn't on the stick any more.", "text/plain; charset=utf-8")
        elif u.path == "/stream":
            j = JOBS.get(qs.get("job"))
            if not j: self.send_error(404); return
            self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.send_header("Cache-Control", "no-store"); self.end_headers()
            while True:
                line = j["q"].get()
                if line is None:
                    j["q"].put(None)    # a reconnecting page sees the end too
                    self.wfile.write(f"event: done\ndata: {j.get('rc', 1)}\n\n".encode()); self.wfile.flush(); break
                self.wfile.write(("data: " + json.dumps(line) + "\n\n").encode()); self.wfile.flush()
        else: self.send_error(404)
    def _post(self):
        u = urllib.parse.urlparse(self.path); qs = dict(urllib.parse.parse_qsl(u.query))
        if qs.get("t") != TOKEN: self.send_error(403); return
        try:
            n = min(int(self.headers.get("Content-Length") or 0), 1_000_000)
            p = json.loads(self.rfile.read(n) or b"{}") if n else {}
        except ValueError:
            p = None
        if not isinstance(p, dict): raise Nope("The app sent something Unbrick couldn't read. Try again.")
        if u.path == "/run":
            # Unlocking a disk: {"action": "tool", "id": "encryption", "what": "unlock", "name": "/dev/sda3", "secret": the recovery key or password}
            # "secret" is taken out of the request by unlock_cmd, used once and kept nowhere. On the page: a password box (autocomplete off),
            # emptied as soon as this is sent, and never put in the page's address, its log or its saved state.
            action = str(p.get("action") or "")
            c = build(action, p)            # raises Nope with a plain reason if it can't run
            with STARTING:                  # one job at a time: a double click or a reloaded page must not start a second repair
                busy = next((k for k, j in list(JOBS.items()) if not j["done"]), None)
                if busy: self.js({"error": "Something is still running. Wait for it to finish, or press Stop first.", "busy": busy}); return
                job = secrets.token_hex(6); JOBS[job] = {"q": (brain_hook.Queue(problem=PROBLEM) if brain_hook else queue.Queue()), "done": False, "name": p.get("id") if action == "tool" else action}
            threading.Thread(target=run, args=(job, *c), kwargs={"action": action}, daemon=True).start()
            self.js({"job": job})
        elif u.path == "/stop":
            j = JOBS.get(p.get("job"))
            if j:
                stop_job(j)
                for _ in range(60):                       # wait for it to end, so the page never says "stopped" too early
                    if j["done"]: break
                    time.sleep(0.1)
            self.js({"stopped": not j or j["done"]})
        elif u.path == "/settings":
            self.js({"settings": save_settings(p), "can": capabilities()})
        elif u.path == "/scene-test":
            tests = scene_tests() if OS == "Darwin" else {}
            if p.get("list"): self.js({"scenes": [[k, v[0]] for k, v in tests.items()]}); return
            t = tests.get(str(p.get("name") or ""))
            if not t: self.js({"error": "That animation isn't on this stick yet."}); return
            cmd = [python()] + t[1]; uid = os.environ.get("UNBRICK_UID")
            if os.geteuid() == 0 and uid: cmd = ["launchctl", "asuser", uid, "sudo", "-u", "#" + uid] + cmd
            try: subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, start_new_session=True); self.js({"ok": True})
            except OSError: self.js({"error": "Couldn't start that animation."})
        elif u.path == "/keep":
            # put recovered files on the person's Desktop (the helper runs as admin, so it is told whose Desktop)
            home = user_home()
            name = "Recovered by Unbrick"; dest = os.path.join(home, "Desktop", name)
            try: os.makedirs(dest, exist_ok=True)
            except OSError: raise Nope("Couldn't make a folder on your Desktop. Your files are safe on the stick, in Recovered.")
            rec = os.path.realpath(os.path.join(STICK, "Recovered")); copied = failed = 0
            for f in (p.get("files") or [])[:50]:
                src = os.path.realpath(str(f))
                if src.startswith(rec + os.sep) and os.path.isfile(src):   # only files this stick recovered
                    base, ext = os.path.splitext(os.path.basename(src)); to = os.path.join(dest, base + ext); n = 1
                    try:
                        while os.path.lexists(to) and not (os.path.isfile(to) and filecmp.cmp(src, to, shallow=False)):
                            n += 1; to = os.path.join(dest, f"{base} ({n}){ext}")     # never write over another file
                        if not os.path.lexists(to):
                            try: shutil.copyfile(src, to + ".part"); os.replace(to + ".part", to)   # half a file must not look whole
                            finally:
                                if os.path.lexists(to + ".part"): os.remove(to + ".part")
                        copied += 1
                    except OSError: failed += 1
            uid = os.environ.get("UNBRICK_UID")
            if uid and hasattr(os, "chown"):
                for root, dirs, fs in os.walk(dest):
                    for n in [root] + [os.path.join(root, x) for x in fs]:
                        try: os.chown(n, int(uid), -1, follow_symlinks=False)
                        except (OSError, ValueError): pass
            if not copied: raise Nope("Couldn't copy the files to your Desktop (its disk may be full). They are safe on the stick, in Recovered.")
            self.js({"dir": dest, "name": name, "copied": copied, "failed": failed})
        elif u.path == "/wifi":
            self.js(wifi_connect(p))
        elif u.path == "/power":
            if not RESCUE: raise Nope("Restart and switch off are only offered when the computer started from the stick.")
            what = choice(p, "what", ("reboot", "poweroff"))
            self.js({}); subprocess.run(["sync"]); subprocess.Popen(["systemctl", what])
        elif u.path == "/desktop":
            if not RESCUE: raise Nope("The simple desktop is offered only when the computer started from the stick.")
            r = subprocess.run(["unbrick-desktop", "on", "--no-reboot"], capture_output=True, text=True, errors="replace")
            if r.returncode: raise Nope((r.stdout or r.stderr).strip() or "The desktop could not be chosen.")
            self.js({}); subprocess.run(["sync"]); subprocess.Popen(["systemctl", "reboot"])
        elif u.path == "/quit":
            if RESCUE: self.js({}); return     # the rescue system's screen is the app: it stays open
            self.js({}); threading.Thread(target=self.server.shutdown, daemon=True).start()
        else: self.send_error(404)

# ---- "Use this computer anyway": the simple desktop on the stick (rescue system only) ----
def desktop_status():
    if not RESCUE or not shutil.which("unbrick-desktop"): return {"available": False}
    r = subprocess.run(["unbrick-desktop", "status"], capture_output=True, text=True, errors="replace")
    why = ""
    try: why = open("/run/unbrick/install-why.txt", errors="replace").read()   # the installer's "why not the internal disk"
    except OSError: pass
    return {"available": r.stdout.startswith("available"), "why": why}

# ---- Wi-Fi (Linux with NetworkManager: the rescue system, and most Linux desktops) ----
def _nmcli(*a, timeout=40):
    if OS != "Linux" or not shutil.which("nmcli"): raise Nope("Wi-Fi can be chosen here only on Linux with NetworkManager. Use the computer's own Wi-Fi menu.")
    try: return subprocess.run(["nmcli", *a], capture_output=True, text=True, errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired: raise Nope("The Wi-Fi took too long to answer. Try again, or plug in a network cable.") from None   # (its own text holds the password)

def _nm_split(line):
    """One line of nmcli -t output: fields split on ":", where a backslash escapes the next character."""
    out, cur, esc = [], "", False
    for c in line:
        if esc: cur += c; esc = False
        elif c == "\\": esc = True
        elif c == ":": out.append(cur); cur = ""
        else: cur += c
    return out + [cur]

def wifi_list():
    """Wi-Fi networks in range, strongest first, and what is connected now."""
    if OS != "Linux" or not shutil.which("nmcli"): return {"error": "Wi-Fi can be chosen here only on Linux with NetworkManager."}
    if "wifi" not in _nmcli("-t", "-f", "TYPE", "device").stdout.split():
        return {"nets": [], "error": "No Wi-Fi was found on this computer (or it needs a driver the stick doesn't have). Plug in a network cable: it connects by itself."}
    _nmcli("radio", "wifi", "on")
    r = _nmcli("-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "device", "wifi", "list", "--rescan", "yes")
    nets = {}
    for l in r.stdout.splitlines():
        f = _nm_split(l)
        if len(f) < 4 or not f[1]: continue
        sig = int(f[2]) if f[2].isdigit() else 0
        if f[1] not in nets or sig > nets[f[1]]["signal"]:
            nets[f[1]] = {"ssid": f[1], "signal": sig, "secure": f[3] not in ("", "--"), "on": f[0] == "*" or nets.get(f[1], {}).get("on", False)}
    return {"nets": sorted(nets.values(), key=lambda n: (not n["on"], -n["signal"]))}

def wifi_connect(p):
    ssid = clean_text(p.get("ssid"), 64); pw = str(p.get("password") or "")[:128]
    if not ssid: raise Nope("Pick a Wi-Fi network first.")
    a = ["device", "wifi", "connect", ssid] + (["password", pw] if pw else [])
    r = _nmcli("--wait", "30", *a)
    if r.returncode == 0: return {"ok": True, "text": f"Connected to {ssid}."}
    m = (r.stderr or r.stdout).lower()
    if "secrets were required" in m or "password" in m or "802-11-wireless-security" in m:
        return {"error": f"{ssid} didn't accept that password. Check it (capital letters count) and try again."}
    return {"error": f"Couldn't connect to {ssid}. Move closer to the router, or plug in a network cable."}

def tempfile_dir():
    import tempfile; return tempfile.gettempdir()

class S(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    def server_bind(self):       # Python's own version looks the address up by name: slow on some Macs, and nothing may touch the network here
        socketserver.TCPServer.server_bind(self); self.server_name, self.server_port = self.server_address[:2]
    def handle_error(self, request, client_address): pass     # never print a traceback for a dropped connection

def window_size(webview, wide=1180, high=780):
    """The window has to fit the screen beside the taskbar, the Dock or the menu bar: on a small laptop its buttons were off the edge."""
    try:
        if OS == "Windows":     # the size Windows tells this program, turned into the units the window is made in (125% and so on)
            import ctypes; from ctypes import wintypes; u = ctypes.windll.user32; r = wintypes.RECT()
            if not u.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0): return wide, high      # SPI_GETWORKAREA
            big = u.GetDpiForSystem() / 96 if hasattr(u, "GetDpiForSystem") else 1
            w, h = (r.right - r.left) / big, (r.bottom - r.top) / big
        elif OS == "Darwin":
            from AppKit import NSScreen; f = NSScreen.mainScreen().visibleFrame().size; w, h = f.width, f.height - 32       # its title bar comes on top
        else: s = webview.screens[0]; w, h = s.width, s.height - 80
        if w < 400 or h < 300: return wide, high          # no believable answer
        return min(wide, int(w) - 16), min(high, int(h) - 16)
    except Exception: return wide, high

def window_spot(wide, high):
    """Windows puts a new window anywhere it likes, so on a small screen one that fits could still hang off the edge: put it in the middle."""
    if OS != "Windows": return {}
    try:
        import ctypes; from ctypes import wintypes; u = ctypes.windll.user32; r = wintypes.RECT()
        if not u.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0): return {}
        big = u.GetDpiForSystem() / 96 if hasattr(u, "GetDpiForSystem") else 1
        return {"x": int(max(0, (r.left + r.right) / big - wide) / 2), "y": int(max(0, (r.top + r.bottom) / big - high) / 2)}
    except Exception: return {}

def keep_sudo():
    while True:
        subprocess.run(["sudo", "-n", "-v"], capture_output=True); time.sleep(60)

def tell(text):
    """Say something when there is no window: opened with a double click, nobody would see it printed."""
    print(text, flush=True)
    try:
        if sys.stdout and sys.stdout.isatty(): return
        if OS == "Windows": import ctypes; ctypes.windll.user32.MessageBoxW(None, text, "Unbrick", 0x10040)     # 0x10000: in front of other windows
        elif OS == "Darwin": subprocess.run(["osascript", "-e", f'display dialog {json.dumps(text, ensure_ascii=False)} with title "Unbrick" buttons {{"OK"}} default button 1'], capture_output=True)
        else:
            for c in (["zenity", "--info", "--no-markup", "--title=Unbrick", "--text=" + text], ["kdialog", "--title", "Unbrick", "--msgbox", text], ["xmessage", "-center", text]):
                if shutil.which(c[0]): subprocess.run(c, capture_output=True); break
    except Exception: pass

def only_one():
    """False when this person already has Unbrick open: two would repair the same computer at the same time. The system lets go of the
    lock by itself when the first one ends, however it ends."""
    import tempfile; f = None
    try:
        f = open(os.path.join(tempfile.gettempdir(), "unbrick-open" + (f"-{os.getuid()}" if hasattr(os, "getuid") else "") + ".lock"), "a+"); only_one.held = f
        if OS == "Windows": import msvcrt; f.seek(0); msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else: import fcntl; fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as ex: return f is None or ex.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK)     # no lock possible here: never a reason not to open
    return True

def ready():
    """Pick the tools' Python before the first button is pressed, so that press doesn't wait for it."""
    try: python()
    except Nope: pass      # said when a tool is started

def close_with_window(srv, pid):
    """The admin helper must not outlive its window, also when that crashed or was forced to quit."""
    if OS == "Windows":
        import ctypes; k = ctypes.windll.kernel32; k.OpenProcess.restype = ctypes.c_void_p
        h = k.OpenProcess(0x100000, False, pid)                      # SYNCHRONIZE: wait for it to end
        if not h: return
        k.WaitForSingleObject(ctypes.c_void_p(h), 0xFFFFFFFF)
    else:
        while True:
            try: os.kill(pid, 0)
            except ProcessLookupError: break
            except OSError: pass
            time.sleep(3)
    srv.shutdown()

def main():
    # --serve PORTFILE : the admin helper. Runs the repair engine with admin rights, no window.
    # (default, packaged app): the window. Asks for admin rights the native way, starts the helper, shows the UI.
    # --no-browser / --browser : the old dev modes.
    if "--serve" in sys.argv:
        global TOKEN
        portfile = sys.argv[sys.argv.index("--serve") + 1]; tf = os.path.join(os.path.dirname(portfile), "token")
        if os.path.isfile(tf): TOKEN = open(tf).read().strip(); os.remove(tf)
        sys.dont_write_bytecode = True      # reading the stick must not write to it
        if OS == "Windows" and getattr(sys, "frozen", False):      # programs started from here must load Windows' own parts, not the ones packed in the app
            import ctypes; ctypes.windll.kernel32.SetDllDirectoryW(None)
        srv = S(("127.0.0.1", 0), H)
        tmp = portfile + ".tmp"; open(tmp, "w").write(str(srv.server_address[1])); os.chmod(tmp, 0o644); os.replace(tmp, portfile)
        threading.Thread(target=ready, daemon=True).start(); pid = os.environ.get("UNBRICK_WINDOW_PID", "")
        if pid.isdigit(): threading.Thread(target=close_with_window, args=(srv, int(pid)), daemon=True).start()
        srv.serve_forever()
    elif "--no-browser" in sys.argv or "--browser" in sys.argv:
        if OS != "Windows" and os.geteuid() != 0 and shutil.which("sudo"): threading.Thread(target=keep_sudo, daemon=True).start()
        srv = S(("127.0.0.1", int(os.environ.get("UNBRICK_PORT", "0") or 0)), H); url = f"http://127.0.0.1:{srv.server_address[1]}/?t={TOKEN}"
        if "--browser" in sys.argv: threading.Timer(0.5, lambda: webbrowser.open(url)).start()
        else:
            try: open(os.path.join(STICK, ".gui-url"), "w").write(url)
            except OSError: print(url, flush=True)   # a read-only stick: whoever started us reads it here
        srv.serve_forever()
    else:
        import tempfile, shlex
        if not os.environ.get("UNBRICK_PREVIEW") and not only_one(): tell("Unbrick is already open. Look for its window."); return
        portfile = os.path.join(tempfile.mkdtemp(prefix="unbrick-"), "port")
        me = [sys.executable] if getattr(sys, "frozen", False) else \
            [sys.executable if OS == "Windows" or os.geteuid() == 0 or os.environ.get("UNBRICK_PREVIEW") else admin_python(), os.path.abspath(__file__)]
        cmd = me + ["--serve", portfile]
        # the token goes in a file only this person (and root) can read: on a command line every user of the computer could see it
        with open(os.path.join(os.path.dirname(portfile), "token"), "w") as f: f.write(TOKEN)
        env = {"UNBRICK_STICK": STICK, "UNBRICK_USER_HOME": user_home(), "UNBRICK_WINDOW_PID": str(os.getpid())}
        if user_id(): env["UNBRICK_UID"] = user_id()
        asking = None      # the program showing the password box, while it does
        if OS == "Windows":   # the packaged exe already asked for admin (UAC) when it opened
            helper = subprocess.Popen(cmd, env=dict(os.environ, **env), creationflags=0x08000000)
        elif os.geteuid() == 0 or os.environ.get("UNBRICK_PREVIEW"):   # preview: no admin, countdown frozen
            helper = subprocess.Popen(cmd, env=dict(os.environ, **env))
        elif OS == "Darwin" and subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode == 0:
            # the Terminal launcher already asked for the password (sudo -v): use that, no second prompt
            helper = subprocess.Popen(["sudo", "-n", "env"] + [f"{k}={v}" for k, v in env.items()] + cmd,
                                      stdout=open(portfile + ".log", "w"), stderr=subprocess.STDOUT)
        elif OS == "Darwin":  # the Mac's own password dialog; the helper keeps running in the background
            line = " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items()) + " " + " ".join(shlex.quote(c) for c in cmd) + f" >{shlex.quote(portfile + '.log')} 2>&1 &"
            script = f'do shell script {json.dumps(line, ensure_ascii=False)} with prompt "Unbrick needs your password to check and repair this Mac." with administrator privileges'
            helper = None; asking = subprocess.Popen(["osascript", "-e", script], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, encoding="utf-8", errors="replace")
        else:                 # Linux: the desktop's own admin prompt; it forgets which screen this is, so say it again (Toolshop opens programs there)
            env.update((k, os.environ[k]) for k in ("DISPLAY", "XAUTHORITY") if os.environ.get(k))
            box = "pkexec" if shutil.which("pkexec") else "sudo" if sys.stdin and sys.stdin.isatty() else ""
            if not box: tell(f"This computer has no password box for apps, so Unbrick can't get admin rights. Open a terminal and run: sudo bash {shlex.quote(os.path.join(HERE, 'menu.sh'))}"); sys.exit(1)
            helper = asking = subprocess.Popen([box, "env"] + [f"{k}={v}" for k, v in env.items()] + cmd)
        try: import webview   # the system's own web engine: WebView2 / WebKit / WebKitGTK. Loaded while the helper starts, not after it
        except Exception: webview = None
        if helper is None:
            why = asking.communicate()[1]
            if asking.returncode:
                if "-128" not in why: tell("Unbrick didn't get admin rights, so nothing was checked or changed. Open it again and enter an administrator's name and password.")
                sys.exit(0)   # -128: the person pressed Cancel
        end = time.time() + 120
        while not os.path.exists(portfile):
            if helper is not None and helper.poll() is not None: break      # the helper died: don't wait 2 minutes
            if time.time() > end and (helper is None or helper is not asking): break     # a password box may stay open as long as it takes
            time.sleep(0.05)
        if not os.path.exists(portfile):
            if asking and asking.poll() == 126: sys.exit(0)      # Linux: the person closed the password box
            why = ""
            try: why = open(portfile + ".log", errors="replace").read().strip()[-1500:]
            except OSError: pass
            if why: print(why)
            tell("Unbrick couldn't start its repair helper, so nothing was checked or changed. Open Unbrick again and enter your password when asked. If it keeps happening, restart the computer first.")
            sys.exit(1)
        port = open(portfile).read().strip()
        url = f"http://127.0.0.1:{port}/?t={TOKEN}" + ("&preview=1" if os.environ.get("UNBRICK_PREVIEW") else "")
        def ask(path, post=False):
            """A question to the helper from the window itself. None if it has gone."""
            try: return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(urllib.request.Request(f"http://127.0.0.1:{port}{path}?t={TOKEN}", data=b"{}" if post else None), timeout=2).read()
            except Exception: return None
        left = []
        def bye():
            if not left: left.append(1); ask("/quit", True)
        def leave():
            bye()
            if OS == "Windows":      # the .exe unpacks itself into a folder both use: go last, or Windows says the folder couldn't be removed
                try: helper.wait(20)
                except subprocess.SubprocessError: pass
        try:
            if not webview: raise ImportError
            if OS == "Windows":
                from webview.platforms import winforms
                if winforms.renderer == "mshtml": raise ImportError      # an old PC without Edge's engine: Internet Explorer's can't show the page
            class Api:
                def close(self): bye(); win.destroy()
            wide, high = window_size(webview); spot = window_spot(wide, high)
            win = webview.create_window("Unbrick", url, js_api=Api(), width=wide, height=high, min_size=(min(760, wide), min(520, high)), background_color="#FFFFFF", **spot)
            win.events.closed += bye
            def closing(): win.confirm_close = not left and b"true" in (ask("/busy") or b"")      # closing would stop a repair half way: ask first
            win.events.closing += closing
            if OS == "Darwin":   # the Dock and menu bar say Unbrick with its logo, not Python
                try:
                    from AppKit import NSApplication, NSImage, NSBundle
                    info = NSBundle.mainBundle().infoDictionary()
                    if info is not None: info["CFBundleName"] = "Unbrick"
                    icns = next((f for b in ("unbrick-dock.png", "Unbrick.icns") for f in (os.path.join(STICK, "brand", b), os.path.join(HERE, "..", "brand", b)) if os.path.isfile(f)), None)
                    if icns: NSApplication.sharedApplication().setApplicationIconImage_(NSImage.alloc().initWithContentsOfFile_(icns))
                except Exception: pass
            webview.start(localization={"global.quitConfirmation": "Unbrick is still working. Stop it and close?"})
            leave()
        except Exception:
            # No system web engine for Python (common on Linux and Raspberry Pi OS): an app window from the
            # installed Chromium/Chrome/Edge, with no tabs or address bar, and its own profile so it stays separate.
            prof = os.path.join(os.path.dirname(portfile), "window")   # a shared one hands over to an already open window, and this one's helper stops
            macs = [f"/Applications/{a}.app/Contents/MacOS/{a}" for a in ("Google Chrome", "Microsoft Edge", "Brave Browser", "Chromium")]
            wins = [os.path.join(os.environ.get(v, "C:\\"), "Microsoft", "Edge", "Application", "msedge.exe") for v in ("ProgramFiles(x86)", "ProgramFiles")] if OS == "Windows" else []
            for b in ("chromium", "chromium-browser", "google-chrome", "microsoft-edge", "brave-browser", *macs, *wins):
                if shutil.which(b) or os.path.isfile(b):
                    t = time.time(); r = subprocess.run([b, f"--app={url}", f"--user-data-dir={prof}", "--window-size=1180,780", "--no-first-run", "--class=Unbrick"],
                                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    if r.returncode and time.time() - t < 5: continue      # this browser couldn't open: try the next
                    leave(); break
            else:
                if not webbrowser.open(url): bye(); tell("Unbrick couldn't find a web browser to show itself in. Install one, such as Chromium or Firefox, and open Unbrick again."); sys.exit(1)
                print(f"Unbrick is open at {url}. Close this window to stop.")
                try: input()
                except (EOFError, RuntimeError, OSError):      # opened with a double click: there is no window to close, so stay until Quit is pressed on the page
                    while ask("/busy") is not None: time.sleep(3)
                leave()

if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        pass
    except SystemExit:
        raise
    except Nope as ex:
        tell(str(ex)); sys.exit(1)
    except OSError as ex:
        why = plain(str(ex))
        tell("Unbrick couldn't start. " + (why if why not in ("", GENERIC) else "A file or network port it needs is unavailable. Restart the computer and try again."))
        sys.exit(1)
    except Exception:
        tell("Unbrick couldn't start because of an unexpected problem. Close it and open it again; if that fails, restart the computer.")
        sys.exit(1)
