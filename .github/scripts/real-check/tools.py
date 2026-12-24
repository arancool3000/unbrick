"""What real-check runs: every tool's look-only command, and the fixes that are safe to make and undo on a throwaway computer."""
import os, re, struct, subprocess, sys, time, zlib

OS = {"Linux": "linux", "Darwin": "mac", "Windows": "win"}[__import__("platform").system()]

# what the person would type in the app's box, for tools that need it
TYPED = {"fixhelper": {"name": "laptop will not connect to wifi"}, "deeprecover": {"name": "holiday budget"}, "nopower": {"name": "dell"},
         "settingsguide": {"what": "status", "permission": "full-disk"}, "tvrescue": {"name": "samsung UE55TU7100"}, "consolerescue": {"name": "ps5"}, "biosrescue": {"name": "dell 7XQ1234"}}
# seconds before a look counts as hung (everything else: 120)
LIMITS = {"apps": 240, "diskspace": 300, "deeprecover": 300, "explain": 240, "revive": 420, "lifesupport": 420, "slowpc": 180, "hwdetective": 180, "peripherals": 180, "migrate": 240,
          "brokenfiles": 240, "undo": 180, "phonebackups": 180, "drivers": 240, "backups": 180, "hardware": 180}

# the scripts the app starts from other buttons, or that the main check uses.  name: (systems, command, seconds)
MORE = {
    "stick: selfcheck": ("all", ["PY", "selfcheck.py", "verify", "--stick", "STICK"], 120),
    "stick: starts a PC?": ("all", ["PY", "stickcheck.py", "check", "--stick", "STICK"], 60),
    "stick: what's missing": ("linux mac", ["SH", "finish-stick.sh"], 90),
    "stick: what's missing (win)": ("win", ["PS", "finish-stick.ps1"], 90),
    "privacy facts": ("all", ["PY", "privacy.py"], 30),
    "privacy watch": ("all", ["PY", "privacy.py", "watch"], 60),
    "drives list": ("all", ["PY", "drivetools.py", "list"], 60),
    "safety precheck": ("all", ["PY", "safety.py", "precheck", "--no-ask"], 60),
    "safety names": ("all", ["PY", "safety.py", "names", "HOME/Downloads"], 60),
    "outbreak list": ("all", ["PY", "outbreak.py", "list"], 30),

    "status light": ("all", ["PY", "brain.py", "ping"], 30),
    "share preview": ("all", ["PY", "community.py", "share", "REPORT", "--show"], 60),
    "hide names in report": ("all", ["PY", "redact.py", "REPORT", "--summary", "-o", "TMP/clean.txt", "--force"], 60),
    "guardian status": ("linux mac", ["SH", "guardian-unix.sh", "status"], 60),
    "server mode status": ("linux mac", ["SH", "servermode.sh", "status"], 60),
    "auto-start status": ("linux mac", ["SH", "autostart-install.sh", "status"], 60),
    "ActiveRepair status": ("linux", ["SH", "activerepair.sh", "status"], 60),
    "behaviour status": ("linux", ["PY", "behaviour.py", "status"], 60),
    "network guard status": ("linux", ["PY", "netguard.py", "status"], 60),
    "system files": ("linux", ["PY", "checkfiles.py"], 300),
    "system file rights": ("linux", ["PY", "checkfiles.py", "--perms"], 180),
    "behaviour watch (dry run)": ("mac", ["PY", "behaviour-mac.py", "STICK", "--dry-run", "--seconds", "20", "--watch", "TMP", "--state", "TMP/state"], 90),
    "behaviour status (mac)": ("mac", ["PY", "behaviour-mac.py", "STICK", "status"], 60),
    "revive a Mac": ("mac", ["SH", "revive-mac.sh", "--check"], 60),
    "ransomware check": ("win", ["PS", "ransomware.ps1", "-Mode", "scan"], 240),
    "fake pop-ups": ("win", ["PS", "notification-spam.ps1", "-Mode", "scan"], 90),
    "self-repair status": ("win", ["PS", "selfheal-windows.ps1", "status"], 60),
    "auto-start status (win)": ("win", ["PS", "autostart-install.ps1", "status"], 60),
    "behaviour watch (dry run, win)": ("win", ["PS", "behaviour-windows.ps1", "-Stick", "STICK", "-DryRun", "-Seconds", "25", "-Watch", "TMP"], 150),
    "behaviour status (win)": ("win", ["PS", "behaviour-windows.ps1", "status"], 60),
    "encryption status": ("win", ["PS", "encryption.ps1", "-Status"], 60),
    "disk guard": ("win", ["PS", "diskguard.ps1", "check"], 120),      # (its "gate" says nothing when all is well, on purpose)
}

# files that are never run on their own here, and why. A file in neither place is reported, so a new tool isn't forgotten.
NOT_RUN = {
    "part of another tool, or talks only to the AI helper": "learnhw.py cardtc.py ed25519verify.py doctorkit.py rescuekit.py brain_hook.py learn.sh apps-common.sh encryption-gate.sh gui.py kioskguard.ps1 redact.py unbrick-zram.sh report_html.py memcatch.py canary.py quarantine.sh quarantine.ps1",
    "asks questions or shows a menu": "ai-help.sh menu.sh diskcopy.sh recover.sh thirdparty.ps1 analyze-ransomware.py unlock.py protect-heal.sh live-migrate.sh ai-safe-report.sh",
    "runs only from the rescue stick": "offline-repair.sh winrecover.sh winpe-menu.ps1 outbreak-pe.ps1",
    "watches until stopped (run by the Guardian round trip)": "live.py tripwire-mac.py guardian.ps1 defender-shield.ps1",
    "downloads a lot or stores copies": "prepare.sh prepare-mac.sh netdrivers-fetch.py thirdparty-fetch.py extra-sigs.py",
    "needs the thing it repairs": "whatbroke.py",
}

def app_ids(gui):
    return [t for t in dict.fromkeys(gui.TOOLS) if re.fullmatch(r"[a-z0-9]+", t)]

# ---- round trips: plant something harmless, fix, look, undo, look again. Never on a computer anyone uses. ----
HOSTS = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), r"System32\drivers\etc\hosts") if OS == "win" else "/etc/hosts"
EVIL = "203.0.113.77 www.paypal.com paypal.com"        # an address set aside for examples: it leads nowhere

def admin(*argv, text=None):
    """Run one command for the test itself, with admin rights."""
    a = list(argv) if OS == "win" or os.geteuid() == 0 else ["sudo", "-n", *argv]
    r = subprocess.run(a, input=text, capture_output=True, text=True, timeout=120, errors="replace")
    if r.returncode: raise RuntimeError(f"couldn't set up the test: {' '.join(argv)[:80]}: {(r.stderr or r.stdout).strip()[:200]}")
    return r.stdout

def read(p):
    try:
        with open(p, encoding="utf-8", errors="replace") as f: return f.read()
    except OSError: return ""

def write(p, data):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f: f.write(data if isinstance(data, bytes) else data.encode())
    return p

class Trip:
    """name, systems, fix and undo commands; plant() sets the fault up, fixed()/back() return None or what's wrong, clean() removes the fault."""
    systems = "linux mac win"; seconds = 300; env = {}; undo = None; same = True      # same: after undo the computer must be exactly as before the fix
    told = ()      # (change, words): a change that may stay after undo, but only if the tool said so in these words
    def plant(self, x): pass
    def fixed(self, x): return None
    def back(self, x): return None
    def clean(self, x): pass

class Hosts(Trip):
    name = "scamcheck: hijacked web address"
    fix = [["PY", "scamcheck.py", "--stick", "STICK"]]; undo = [["PY", "scamcheck.py", "undo", "--stick", "STICK"]]
    def plant(self, x):
        with open(HOSTS, "rb") as f: self.old = f.read()
        if OS == "win":
            with open(HOSTS, "a", newline="") as f: f.write("\r\n" + EVIL + "\r\n")
        else: admin("tee", "-a", HOSTS, text="\n" + EVIL + "\n")
    def fixed(self, x): return "the planted hijack is still in the hosts file" if EVIL in read(HOSTS) else None
    def back(self, x): return None if EVIL in read(HOSTS) else "undo didn't put the hosts file back"
    def clean(self, x):
        if OS == "win": write(HOSTS, self.old)
        else: admin("tee", HOSTS, text=self.old.decode("utf-8", "replace"))

class Startup(Trip):
    name = "startup: switch one program off"; systems = "mac win"; env = {"STARTUP_NAME": "unbrickrealcheck"}
    fix = [["PY", "startupcleaner.py"]]; undo = [["PY", "startupcleaner.py", "undo"]]
    KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run"
    def there(self, x):
        if OS == "mac": return os.path.isfile(self.p)
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.KEY) as k: return winreg.QueryValueEx(k, "UnbrickRealCheck") == (self.v, winreg.REG_EXPAND_SZ)
        except OSError: return False
    def plant(self, x):
        self.p = os.path.join(x["HOME"], "Library/LaunchAgents/com.example.unbrickrealcheck.plist"); self.v = r"%SystemRoot%\System32\where.exe unbrick"
        if OS == "mac":
            write(self.p, '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n<plist version="1.0"><dict>'
                  "<key>Label</key><string>com.example.unbrickrealcheck</string><key>ProgramArguments</key><array><string>/usr/bin/true</string></array><key>RunAtLoad</key><true/></dict></plist>\n")
        else:
            import winreg
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.KEY) as k: winreg.SetValueEx(k, "UnbrickRealCheck", 0, winreg.REG_EXPAND_SZ, self.v)
    def fixed(self, x): return "the start-up program is still on" if self.there(x) else None
    def back(self, x): return None if self.there(x) else "undo didn't put the start-up program back exactly as it was"
    def clean(self, x):
        if OS == "mac":
            if os.path.exists(self.p): os.remove(self.p)
        else:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.KEY, 0, winreg.KEY_WRITE) as k: winreg.DeleteValue(k, "UnbrickRealCheck")

def png(w=48, h=32):
    """A small, healthy picture."""
    chunk = lambda k, d: struct.pack(">I", len(d)) + k + d + struct.pack(">I", zlib.crc32(k + d))
    rows = b"".join(b"\0" + bytes((x * 5 % 256, y * 7 % 256, 120)[c] for x in range(w) for c in range(3)) for y in range(h))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")
PNG = png()

class FileOpen(Trip):
    name = "fileopen: photo with the wrong name"; undo = [["PY", "fileopen.py", "undo"]]
    fix = [["PY", "fileopen.py", "TMP/open me"]]
    def plant(self, x): self.d = os.path.join(x["TMP"], "open me"); write(os.path.join(self.d, "holiday.txt"), PNG)
    def fixed(self, x): return None if any(f.lower().endswith(".png") for f in os.listdir(self.d)) else "no copy with the right name was made"
    def back(self, x): return None if os.listdir(self.d) == ["holiday.txt"] else f"left behind: {os.listdir(self.d)}"

class BrokenFile(Trip):
    name = "brokenfiles: damaged zip"; undo = [["PY", "fixers/brokenfiles/fixfile.py", "--undo", "last"]]
    fix = [["PY", "fixers/brokenfiles/fixfile.py", "TMP/broken"]]
    def plant(self, x):
        import io, zipfile
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z: z.writestr("letter.txt", "Dear all, this is a letter.\n" * 200); z.writestr("list.txt", "milk, bread\n" * 200)
        self.d = os.path.join(x["TMP"], "broken"); self.data = b.getvalue()[:-60]; write(os.path.join(self.d, "papers.zip"), self.data)      # its table of contents is cut off
    def fixed(self, x):
        import zipfile
        for d, _, fs in os.walk(self.d):
            for f in fs:
                p = os.path.join(d, f)
                if f.lower().endswith(".zip") and zipfile.is_zipfile(p):
                    with zipfile.ZipFile(p) as z:
                        if z.testzip() is None and z.read("letter.txt").startswith(b"Dear all"): return None
        return "no working copy of the zip was made"
    def back(self, x): return None if os.listdir(self.d) == ["papers.zip"] and open(os.path.join(self.d, "papers.zip"), "rb").read() == self.data else f"left behind: {os.listdir(self.d)}"

def simple(name, systems, fix, undo=None, seconds=300, same=True, **more):
    return type("T", (Trip,), {"name": name, "systems": systems, "fix": fix, "undo": undo, "seconds": seconds, "same": same, **more})()

TRIPS = [
    Hosts(), Startup(), FileOpen(), BrokenFile(),
    simple("guardian: install, remove", "linux mac", [["SH", "guardian-unix.sh", "install"], ["SH", "guardian-unix.sh", "status"]], [["SH", "guardian-unix.sh", "uninstall"]], 420),
    simple("guardian: install, remove (win)", "win", [["PS", "guardian.ps1", "install"]], [["PS", "guardian.ps1", "uninstall"]], 420,
           told=[(r"Windows Defender\\Real-Time Protection\\Disable\w+: 1 -> 0", r"real-time protection was off before Guardian, and it was left on")]),
    simple("auto-start: on, off", "linux mac", [["SH", "autostart-install.sh", "install", "--yes"], ["SH", "autostart-install.sh", "status"]], [["SH", "autostart-install.sh", "uninstall"]]),
    simple("auto-start: on, off (win)", "win", [["PS", "autostart-install.ps1", "install", "-Yes"], ["PS", "autostart-install.ps1", "status"]], [["PS", "autostart-install.ps1", "uninstall"]]),
    simple("Defender shield: on, off", "win", [["PS", "defender-shield.ps1", "install"], ["PS", "defender-shield.ps1", "status"]], [["PS", "defender-shield.ps1", "uninstall"]]),
    simple("self-repair: on, off", "win", [["PS", "selfheal-windows.ps1", "install"], ["PS", "selfheal-windows.ps1", "status"]], [["PS", "selfheal-windows.ps1", "uninstall"]]),
    simple("everyday fixes", "linux", [["SH", "fixers/apps/apps-linux.sh", "auto"]], [["SH", "fixers/apps/apps-linux.sh", "undo"]], 420),
    simple("everyday fixes (mac)", "mac", [["SH", "fixers/apps/apps-mac.sh", "auto"]], [["SH", "fixers/apps/apps-mac.sh", "undo"]], 420),
    simple("everyday fixes (win)", "win", [["PS", "fixers/apps/apps-windows.ps1", "-Mode", "auto"]], [["PS", "fixers/apps/apps-windows.ps1", "-Undo", "last"]], 600),
    simple("more memory", "linux mac win", [["PY", "morememory.py"]], [["PY", "morememory.py", "undo"]]),
    simple("louder speakers", "linux mac", [["PY", "louder.py"]], [["PY", "louder.py", "undo"]]),
    simple("slow computer", "linux mac win", [["PY", "slowpc.py"]], [["PY", "slowpc.py", "undo"]], 420),
    simple("life support", "linux mac win", [["PY", "lifesupport.py"]], [["PY", "lifesupport.py", "undo"]], 600),
    simple("plugged-in things", "linux mac win", [["PY", "peripherals.py"]], [["PY", "peripherals.py", "undo"]]),
    simple("sound", "linux mac win", [["PY", "audiodoctor.py"]], [["PY", "audiodoctor.py", "undo"]]),
    simple("bluetooth", "linux mac win", [["PY", "btdoctor.py"]]),
    simple("meeting room", "linux mac win", [["PY", "meetingroom.py"]]),
]
# Fixes that are left out on purpose, so nobody thinks they were tried
NOT_FIXED_HERE = ("Not tried here: server mode, network repair, drivers and kiosk guardian (they can cut a test computer off or restart it), disk formatting and disk copies, "
                  "printers, phones, cars and consoles (nothing is plugged in), disk clean-up (over an hour on Windows, and a file can't be made to look as if it arrived months ago).")
