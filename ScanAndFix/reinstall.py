#!/usr/bin/env python3
"""Unbrick reinstall helper: for when repair isn't enough. Official sources only; your files are kept wherever possible.

  python3 reinstall.py check        what this computer can reinstall, and backs up the product key first (Windows)
  python3 reinstall.py repair       Windows: "repair install" from an official Windows ISO in Downloads: reinstalls
                                    Windows over itself KEEPING apps, files and settings (Microsoft's setup /auto upgrade)
  python3 reinstall.py mac-list     Intel or Apple silicon Mac: the full macOS installers Apple offers this Mac
  python3 reinstall.py mac-get VER  download that installer from Apple (softwareupdate --fetch-full-installer)
  python3 reinstall.py mac-stick VER /Volumes/STICK   make a bootable macOS installer on a separate stick (erases it)
"""
import glob, json, os, platform, plistlib, re, subprocess, sys, time

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
HERE = os.path.dirname(os.path.abspath(__file__)); STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
def say(s=""): print(s, flush=True)
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}")
def run(cmd, t=600):
    try: return subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace")
    except Exception: return subprocess.CompletedProcess(cmd, 1, "", "")
def ps(s, t=600): return run(["powershell", "-NoProfile", "-Command", s], t).stdout.strip()
HOME = os.environ.get("UNBRICK_HOME") or os.path.expanduser("~")   # run with admin rights, "~" can be someone else's
def windows_isos():
    found = [p for p in glob.glob(os.path.join(glob.escape(os.path.join(HOME, "Downloads")), "*.iso")) if os.path.basename(p).lower().startswith(("win", "en-us_windows", "en-gb_windows"))]
    return sorted(found, key=os.path.getmtime)
GET_ISO = "download the Windows image from Microsoft (same edition and language as now): https://www.microsoft.com/software-download/windows11 (for Windows 10, end it with windows10). Save it in Downloads"

def win_check():
    say("[1/3] Product key (so Windows activates again after any reinstall)")
    say("  (How it works: PCs sold with Windows carry their key inside the firmware; Unbrick reads it and saves a copy.)")
    ans = ps("'K=' + (Get-CimInstance SoftwareLicensingService).OA3xOriginalProductKey; 'E=' + (Get-CimInstance Win32_OperatingSystem).Caption; "
             "'V=' + (Get-ItemProperty 'HKLM:\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion').DisplayVersion")
    got = dict(l.split("=", 1) for l in ans.splitlines() if l[1:2] == "="); key, edition, ver = (got.get(k, "").strip() for k in "KEV")
    d = os.path.join(STICK, "Prepared", platform.node() or "PC"); saved = True
    if not edition: say("  WARNING: Windows didn't answer, so the product key couldn't be checked. Note it down yourself before reinstalling.")
    else:
        try:
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "windows-key.txt"), "w", encoding="utf-8") as f:
                f.write(f"{edition} {ver}\nFirmware product key: {key or '(none found in the firmware)'}\n")
        except OSError: saved = False
        say(f"  {edition} {ver}. " + ("No key in the firmware: most such PCs reactivate by themselves (check Settings > System > Activation says so first)." if not key else
            "Firmware key saved on the stick (Prepared/.../windows-key.txt)." if saved else
            "WARNING: the key couldn't be saved on the stick (full or locked?). It stays in the PC's firmware."))
    say("[2/3] Official Windows image")
    isos = windows_isos()
    say(f"  Found {os.path.basename(isos[-1])} in Downloads." if isos else "  None in Downloads yet.")
    say("[3/3] Options, gentlest first")
    say("  1. Windows 11 only: Settings > System > Recovery > Fix problems using Windows Update. Keeps everything, no download needed.")
    say("  2. Repair install, with Fix here. Keeps apps, files and settings.")
    say("  3. Settings > System > Recovery > Reset this PC > Keep my files. Removes your apps.")
    say("  4. Clean install. Removes everything, so copy your files off first.")
    return isos

def back_up(): say("  Copy anything you can't lose onto another drive first. A reinstall is meant to keep your files, but no reinstall is without risk.")

def win_repair():
    isos = win_check()
    if not isos: say(f"Next step: {GET_ISO}, then press Fix again. Nothing was changed."); return 1
    if MODE != "auto": back_up(); say("Next step: press Fix to start the repair install."); return 0
    iso = isos[-1]; say(f"  Starting the repair install from {os.path.basename(iso)}. The PC restarts a few times; your files and apps stay.")
    drive = ps(f"(Mount-DiskImage -ImagePath '{iso.replace(chr(39), chr(39) * 2)}' -PassThru | Get-Volume).DriveLetter")
    if not drive: say("  Couldn't open the ISO. Is it a complete download?"); return 1
    setup = f"{drive}:\\setup.exe"
    if not os.path.isfile(setup): say(f"  {os.path.basename(iso)} has no Windows setup inside, so nothing was started. Download the official Windows image."); return 1
    r = run(["cmd", "/c", "start", "", setup, "/auto", "upgrade", "/dynamicupdate", "disable", "/eula", "accept"], 30)
    if r.returncode: say("  Windows setup couldn't be started. Open the image in Downloads and double-click setup.exe."); return 1
    fixed("Windows setup started in repair mode (keep files and apps). Follow its screens."); return 0

MAC_KEEP = ("Next step: to reinstall macOS and keep your files, back up first if you can, then switch the Mac off and start it in Recovery (Intel: hold Command-R while it starts; "
            "Apple chip: hold the power button until Options appears). Choose Reinstall macOS. Nothing has to be downloaded beforehand.")
def mac_list():
    say("  Asking Apple which macOS versions this Mac can have (up to a minute)...")
    r = run(["softwareupdate", "--list-full-installers"], 120).stdout
    vers = re.findall(r"Title: (.+?), Version: ([\d.]+)", r)
    if vers:
        say("  Newest first:")
        for t, v in vers[:6]: say(f"    {t} {v}")
    else: say("  Apple didn't answer. That needs the internet, and macOS 11 or later.")
    say("  Older versions, for older Macs: https://support.apple.com/102662"); say(MAC_KEEP); return 0

def mac_get(ver):
    if MODE != "auto": say(f"  (Check only: Fix downloads macOS {ver} from Apple, several GB.)"); return 0
    say(f"  Downloading macOS {ver} from Apple (this takes a while)..."); r = run(["softwareupdate", "--fetch-full-installer", "--full-installer-version", ver], 7200)
    if r.returncode: say("  Apple's download failed. Check the version number with mac-list."); return 1
    fixed(f"macOS {ver} installer is in Applications"); return 0

def mac_stick(ver, vol):
    apps = glob.glob("/Applications/Install macOS*.app")
    if not apps: say("  Get the installer first (mac-get)."); return 1
    if not vol.startswith("/Volumes/") or not os.path.isdir(vol) or any(os.path.exists(os.path.join(vol, f)) for f in ("ScanAndFix", "System files/ScanAndFix", "Unbrick-USB", "unbrick/unbrick-stick.txt")) or os.path.realpath(STICK + "/").startswith(os.path.realpath(vol) + "/"): say("  Pick a separate stick under /Volumes (not the Unbrick stick)."); return 1
    def version(a):
        try:
            with open(os.path.join(a, "Contents/Info.plist"), "rb") as f: return str(plistlib.load(f).get("DTPlatformVersion") or "")
        except Exception: return ""
    major = lambda v: v.split(".")[:2 if v.startswith("10.") else 1]   # 10.14 and 10.15 are different systems, 14.1 and 14.6 aren't
    mine = [a for a in apps if major(version(a)) == major(ver)]
    if not mine: say(f"  There's no macOS {ver} installer in Applications. Get it first (mac-get {ver})."); return 1
    tool = os.path.join(sorted(mine)[-1], "Contents/Resources/createinstallmedia")
    say(f"  This ERASES {vol} and makes it a macOS installer. In Terminal run:\n    sudo '{tool}' --volume '{vol}'")
    return 0

def main(a):
    cmd = a[0] if a else "check"
    if OS == "Windows":
        if cmd == "repair" or MODE == "auto": return win_repair()
        isos = win_check(); back_up()
        say("Next step: " + ("try option 1 first if you have Windows 11. Otherwise press Fix." if isos else f"try option 1 first if you have Windows 11. Otherwise {GET_ISO}, then press Fix.")); return 0
    if OS == "Darwin":
        if cmd == "mac-get" and len(a) > 1: return mac_get(a[1])
        if cmd == "mac-stick" and len(a) > 2: return mac_stick(a[1], a[2])
        return mac_list()
    say("  On Linux you seldom need to reinstall. Unbrick's repair puts damaged system files back, and Boot doctor repairs start-up.")
    say("Next step: run Repair this computer. If that doesn't help, copy your files off and use your Linux version's own installer stick."); return 0

if __name__ == "__main__":
    try: sys.exit(main(sys.argv[1:]))
    except Exception: say("  The reinstall helper hit something unexpected and stopped."); sys.exit(2)
