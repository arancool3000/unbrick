#!/usr/bin/env python3
"""Unbrick reinstall helper: for when repair isn't enough. Official sources only; your files are kept wherever possible.

  python3 reinstall.py check        what this computer can reinstall, and backs up the product key first (Windows)
  python3 reinstall.py repair       Windows: "repair install" from an official Windows ISO in Downloads: reinstalls
                                    Windows over itself KEEPING apps, files and settings (Microsoft's setup /auto upgrade)
  python3 reinstall.py mac-list     Intel or Apple silicon Mac: the full macOS installers Apple offers this Mac
  python3 reinstall.py mac-get VER  download that installer from Apple (softwareupdate --fetch-full-installer)
  python3 reinstall.py mac-stick VER /Volumes/STICK   make a bootable macOS installer on a separate stick (erases it)
"""
import glob, json, os, platform, re, subprocess, sys, time

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
HERE = os.path.dirname(os.path.abspath(__file__)); STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
def say(s=""): print(s, flush=True)
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}")
def run(cmd, t=600):
    try: return subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace")
    except Exception: return subprocess.CompletedProcess(cmd, 1, "", "")
def ps(s, t=600): return run(["powershell", "-NoProfile", "-Command", s], t).stdout.strip()

def win_check():
    say("[1/3] Product key (so Windows activates again after any reinstall)")
    say("  (How it works: PCs sold with Windows carry their key inside the firmware; Unbrick reads it and saves a copy.)")
    key = ps("(Get-CimInstance SoftwareLicensingService).OA3xOriginalProductKey")
    edition = ps("(Get-CimInstance Win32_OperatingSystem).Caption"); ver = ps("(Get-ItemProperty 'HKLM:\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion').DisplayVersion")
    d = os.path.join(STICK, "Prepared", platform.node() or "PC"); os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "windows-key.txt"), "w") as f:
        f.write(f"{edition} {ver}\nFirmware product key: {key or '(none: this PC uses a digital licence linked to its hardware or Microsoft account)'}\n")
    say(f"  {edition} {ver}. " + ("Firmware key saved on the stick (Prepared/…/windows-key.txt)." if key else
        "No key in the firmware: Windows will reactivate by itself (digital licence)."))
    say("[2/3] Official Windows image")
    isos = sorted(glob.glob(os.path.join(os.path.expanduser("~"), "Downloads", "Win*.iso")), key=os.path.getmtime)
    if isos: say(f"  Found {os.path.basename(isos[-1])} in Downloads: 'repair' can use it.")
    else: say("  Download the official ISO from Microsoft (same edition and language): https://www.microsoft.com/software-download/windows11"
              " (Windows 10: .../windows10). Save it in Downloads, then choose Fix.")
    say("[3/3] Options, gentlest first")
    say("  1 Repair install (keeps apps, files, settings): Fix here.  2 Settings > System > Recovery > 'Fix problems using Windows Update'"
        " (Windows 11, keeps everything).  3 Reset this PC > Keep my files (removes apps).  4 Clean install (back up first).")

def win_repair():
    isos = sorted(glob.glob(os.path.join(os.path.expanduser("~"), "Downloads", "Win*.iso")), key=os.path.getmtime)
    if not isos: say("  No Windows ISO in Downloads yet: see 'check' for the official link."); return 1
    win_check()
    if MODE != "auto": say("  (Check only: choose Fix to start the repair install.)"); return 0
    iso = isos[-1]; say(f"  Starting the repair install from {os.path.basename(iso)}. The PC restarts a few times; your files and apps stay.")
    drive = ps(f"(Mount-DiskImage -ImagePath '{iso}' -PassThru | Get-Volume).DriveLetter")
    if not drive: say("  Couldn't open the ISO. Is it a complete download?"); return 1
    setup = f"{drive}:\\setup.exe"
    run(["cmd", "/c", "start", "", setup, "/auto", "upgrade", "/dynamicupdate", "disable", "/eula", "accept"], 30)
    fixed("Windows setup started in repair mode (keep files and apps). Follow its screens."); return 0

def mac_list():
    r = run(["softwareupdate", "--list-full-installers"], 120).stdout
    vers = re.findall(r"Title: (.+?), Version: ([\d.]+)", r)
    if not vers: say("  Apple didn't offer installers right now (needs internet)."); return 1
    say("  Full macOS installers Apple offers this Mac (newest first):")
    for t, v in vers[:12]: say(f"    {t} {v}")
    say("  Get one with: reinstall.py mac-get <version>. Older macOS for old Macs: https://support.apple.com/102662"); return 0

def mac_get(ver):
    if MODE != "auto": say(f"  (Check only: Fix downloads macOS {ver} from Apple, several GB.)"); return 0
    say(f"  Downloading macOS {ver} from Apple (this takes a while)..."); r = run(["softwareupdate", "--fetch-full-installer", "--full-installer-version", ver], 7200)
    if r.returncode: say("  Apple's download failed. Check the version number with mac-list."); return 1
    fixed(f"macOS {ver} installer is in Applications"); return 0

def mac_stick(ver, vol):
    apps = glob.glob("/Applications/Install macOS*.app")
    if not apps: say("  Get the installer first (mac-get)."); return 1
    if not vol.startswith("/Volumes/") or os.path.basename(vol).lower() == "unbrick": say("  Pick a separate stick under /Volumes (not the Unbrick stick)."); return 1
    tool = os.path.join(sorted(apps)[-1], "Contents/Resources/createinstallmedia")
    say(f"  This ERASES {vol} and makes it a macOS installer. In Terminal run:\n    sudo '{tool}' --volume '{vol}'")
    return 0

def main(a):
    cmd = a[0] if a else "check"
    if OS == "Windows": return win_repair() if cmd == "repair" or MODE == "auto" else (win_check() or 0)
    if OS == "Darwin":
        if cmd == "mac-get" and len(a) > 1: return mac_get(a[1])
        if cmd == "mac-stick" and len(a) > 2: return mac_stick(a[1], a[2])
        return mac_list()
    say("  Linux: reinstalling is your distribution's installer; Unbrick's Boot doctor and package repair usually make it unnecessary."); return 0

if __name__ == "__main__":
    try: sys.exit(main(sys.argv[1:]))
    except Exception: say("  The reinstall helper hit something unexpected and stopped."); sys.exit(2)
