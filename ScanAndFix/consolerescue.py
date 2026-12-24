#!/usr/bin/env python3
"""Unbrick console system reinstall: a PS5, PS4 or Xbox that won't start, prepared from this computer.

Downloads the OFFICIAL full system file from PlayStation's / Xbox's own servers, lays it out exactly as the
console reads it (a folder you copy to a stick by default), and shows the button steps.
(The consoles tool, consoles.py, checks a file you already downloaded and covers TVs, Fire TV, Roku, etc.)

  consolerescue.py ps5|ps4|xbox|switch [--file F] [--out FOLDER] [--to /Volumes/STICK [--format vfat|exfat|ntfs --confirm "NAME SIZE"]]
                   [--probe]   check the official link only, download nothing
MODE=scan (Show steps) explains only. MODE=auto (Prepare) downloads and prepares the folder.
"""
import os, re, struct, sys, urllib.error
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rescuekit import *  # noqa

PS_PAGE = {"ps5": "https://www.playstation.com/en-us/support/hardware/ps5/system-software/",
           "ps4": "https://www.playstation.com/en-us/support/hardware/ps4/system-software/"}
XBOX_OSU1 = "https://www.xbox.com/xboxone/osu1"   # Microsoft's own short link; redirects to download.microsoft.com/.../OSU1.zip
XBOX_PAGE = "https://support.xbox.com/help/hardware-network/console/offline-system-update-diagnostic-tool"
XBOX_TROUBLE = "https://support.xbox.com/help/hardware-network/console/xbox-startup-troubleshooter"
SWITCH_PAGE = "https://en-americas-support.nintendo.com/"
PUP_MAGIC = (b"SLB2",)

DEV = {
 "ps5": dict(name="PlayStation 5", fs=("vfat", "exfat"), dest="PS5/UPDATE/PS5UPDATE.PUP", min=500 * MB),
 "ps4": dict(name="PlayStation 4", fs=("vfat", "exfat"), dest="PS4/UPDATE/PS4UPDATE.PUP", min=500 * MB),
 "xbox": dict(name="Xbox Series X|S / Xbox One", fs=("ntfs",), dest="$SystemUpdate/", min=1 * GB),
 "switch": dict(name="Nintendo Switch", fs=(), dest=None),
}
ALIASES = {"playstation5": "ps5", "playstation 5": "ps5", "ps5slim": "ps5", "ps5pro": "ps5", "playstation4": "ps4", "playstation 4": "ps4", "ps4pro": "ps4",
           "xboxone": "xbox", "xboxseries": "xbox", "seriesx": "xbox", "seriess": "xbox", "xbox one": "xbox", "nintendo": "switch", "switch2": "switch", "oled": "switch"}


OLDER = {r"360": ("The Xbox 360", "https://support.xbox.com"), r"\bps ?3\b|playstation ?3": ("The PlayStation 3", "https://www.playstation.com/support")}


def which(text):
    t = (text or "").lower().strip()
    if any(re.search(rx, t) for rx in OLDER): return None      # an older console: this file would be the wrong one
    for k in DEV:
        if t.startswith(k) or re.search(rf"\b{k}\b", t): return k
    flat = t.replace(" ", "")
    for k in DEV:
        if flat.startswith(k): return k
    for a, k in ALIASES.items():
        if a.replace(" ", "") in flat: return k
    return None


def ps_reinstall_url(dev):
    """The full-reinstall (rec_) PUP link from PlayStation's own system-software page, checked to be a real PUP."""
    say("  Looking for the official reinstall file on PlayStation's own site...")
    html = fetch_text(PS_PAGE[dev])
    host = rf"https://pc\.{dev}\.update\.playstation\.net/[^\"'<> ]+/rec_[^\"'<> /]+/{dev.upper()}UPDATE\.PUP"
    m = re.findall(host, html)
    if not m: raise Stop(f"PlayStation's page didn't list the reinstall file this time. Open {PS_PAGE[dev]} and choose the "
                         f"'Reinstall the console software' download, then put it in Downloads and run Prepare again.")
    url = sorted(set(m))[-1]; total, _ = probe(url, PUP_MAGIC)
    say(f"  Official reinstall file: {url}\n  ({hsize(total)}, starts like a real PlayStation update file)")
    return url, total


def steps(dev):
    d = DEV[dev]; say(f"\n=== {d['name']}: what to do ===")
    if dev in ("ps5", "ps4"):
        n = dev.upper()
        say(f"""This REINSTALLS the system software and ERASES everything on the console (games, saves not in the cloud, settings).
Try Safe Mode option 3 'Update System Software' or 'Rebuild Database' first if you can; option 7 is the last resort.

The stick: FAT32 or exFAT. At its top level a folder {n}, inside it UPDATE, inside that {n}UPDATE.PUP
  (capital letters, exactly). Prepare builds that layout for you.
Steps:
  1. Turn the console fully off (power light off, not orange rest mode).
  2. Plug the stick into a {'front USB-A' if dev == 'ps5' else 'USB'} port.
  3. Hold the power button; let go after the SECOND beep (about 7 seconds). It starts in Safe Mode.
  4. Connect the controller with a USB cable and press the PS button.
  5. Choose {'7 Reset PS5 (Reinstall System Software)' if dev == 'ps5' else '7 Initialise PS4 (Reinstall System Software)'} > Update from USB Storage Device > OK.
  6. Wait; it restarts on its own. Don't turn it off.
If it says the file can't be found: the folder names are wrong, or the stick isn't FAT32/exFAT.
If it says it can't use the file: you used the small update file, not the reinstall file. Prepare always uses the reinstall one.
Official page (download and Safe Mode instructions): {PS_PAGE[dev]}""")
    elif dev == "xbox":
        say(f"""The Offline System Update (OSU1) puts the newest system software on the Xbox without the internet, keeping games and apps.

The stick: NTFS, at least 8 GB. At its top level the folder $SystemUpdate with the files from OSU1.zip inside.
  Prepare unzips OSU1.zip into that layout. A Mac can't write NTFS: copy the folder on a Windows PC, or format the stick there.
Steps (Xbox Startup Troubleshooter):
  1. Turn the console off and unplug the power cable for 30 seconds, then plug it back in.
  2. Hold PAIR (Series X|S, One S/X: the button on the side/front) and EJECT (not on all-digital consoles), then press the Xbox button.
     Keep holding PAIR and EJECT 10-15 seconds until you hear two power-up tones, then let go.
  3. The Xbox Startup Troubleshooter opens. Plug in the stick; 'Offline system update' becomes available. Choose it.
  4. Wait; the console restarts when done.
If 'Offline system update' stays grey: the stick isn't NTFS or the $SystemUpdate folder isn't at the top level.
Official pages: {XBOX_PAGE} and {XBOX_TROUBLE}""")
    else:
        say(f"""The Switch has NO official way to reinstall its system from USB or a microSD card. Use Maintenance Mode:
  1. Turn it fully off (hold POWER 3 seconds > Power Options > Turn Off; or hold POWER 12 seconds if frozen).
  2. Hold Volume Up AND Volume Down, and press POWER once. Keep holding the volume buttons until Maintenance Mode appears.
  3. Choose 'Update System' (needs internet; keeps your data) first.
     'Initialize Console Without Deleting Save Data' is next. 'Initialize Console' erases everything.
  If it won't reach Maintenance Mode, or shows an error code there, the Switch needs Nintendo's repair service.
Official help: {SWITCH_PAGE} (search 'Maintenance Mode')""")


def room_for(out, need):
    """Stop before a long download that could never fit."""
    p = os.path.abspath(out)
    while not os.path.isdir(p) and os.path.dirname(p) != p: p = os.path.dirname(p)
    free = shutil.disk_usage(p).free
    if need and free < need + GB // 2:
        raise Stop(f"This needs {hsize(need)} of free space and there is only {hsize(free)}. Free some space, or choose a folder on another drive with --out. Nothing was downloaded.")


def unzipped(src, out):
    """An earlier Prepare already unzipped this very file, completely."""
    with zipfile.ZipFile(src) as z: want = {i.filename: i.file_size for i in z.infolist() if not i.is_dir() and i.filename.lower().startswith("$systemupdate/")}
    have = {os.path.relpath(os.path.join(r, f), out).replace(os.sep, "/"): os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(os.path.join(out, "$SystemUpdate")) for f in fs}
    return bool(want) and want == have


def prepare(dev, a):
    d = DEV[dev]
    if dev == "switch": steps(dev); return
    out = a.out or default_out("console", dev)
    if dev in ("ps5", "ps4"):
        src = a.file or find_download(rf"^{dev}UPDATE( ?\(\d+\))?\.PUP$")
        if src:
            with open(src, "rb") as f:
                head = f.read(16)
                if head[:4] not in PUP_MAGIC: raise Stop(f"{src} doesn't start like a PlayStation update file (maybe a saved web page). Not used.")
            size = os.path.getsize(src)
            # Sony's small update file has the same name and start; the reinstall file holds more parts (PS5 2 not 1, PS4 4 not 2)
            if len(head) == 16 and struct.unpack("<I", head[12:16])[0] < {"ps5": 2, "ps4": 4}[dev]:
                raise Stop(f"{src} is Sony's small UPDATE file, not the reinstall file, so option 7 on the console would refuse it. "
                           "Move it out of Downloads and press Prepare to fetch the right one.")
            if size < d["min"]: raise Stop(f"{os.path.basename(src)} is only {hsize(size)}: that's the small update file or an unfinished download. "
                                           f"The reinstall file is over 1 GB. Delete it and press Prepare to fetch the right one.")
            say(f"  Using {src} ({hsize(size)})")
        else:
            url, total = ps_reinstall_url(dev)
            if a.probe: say("  --probe: link checked, nothing downloaded."); return
            dst = os.path.join(out + "-download", f"{dev.upper()}UPDATE.PUP"); room_for(out, total * (1 if os.path.isfile(dst) else 2))
            src = download(url, dst, PUP_MAGIC, d["min"])
        say("  Putting it in the right folder...")
        place(src, out, d["dest"])
    else:
        src = a.file or find_download(r"^\$?OSU1( ?\(\d+\))?\.zip$")
        if not src:
            say("  Looking for the official file on Microsoft's own site...")
            total, _ = probe(XBOX_OSU1, (b"PK\x03\x04",)); say(f"  Official OSU1.zip: {XBOX_OSU1} ({hsize(total)}, a real zip)")
            if a.probe: say("  --probe: link checked, nothing downloaded."); return
            dst = os.path.join(out + "-download", "OSU1.zip"); room_for(out, total * (1 if os.path.isfile(dst) else 2))
            src = download(XBOX_OSU1, dst, (b"PK\x03\x04",), d["min"])
        if not zipfile.is_zipfile(src): raise Stop(f"{src} is damaged or only partly downloaded. Delete it, then press Prepare to fetch it again.")
        names = zip_members(src, r".")
        if not any(n.lower().startswith("$systemupdate/") for n in names): raise Stop("That zip doesn't contain the $SystemUpdate folder, so it isn't OSU1. Not used.")
        if a.to and not a.format and os.path.isdir(os.path.join(a.to, "$SystemUpdate")):
            raise Stop("The stick already has a $SystemUpdate folder on it. Delete that first, so old and new files can't get mixed. Nothing was copied.")
        old = os.path.join(out, "$SystemUpdate")
        if unzipped(src, out): say("  It was already unzipped by an earlier Prepare, so that copy is used.")
        else:
            if os.path.isdir(old):      # files from an earlier version must not get mixed with this one
                if a.out: raise Stop(f"{out} already has a $SystemUpdate folder in it. Choose a new, empty folder.")
                aside = f"{out}-old-{time.strftime('%Y%m%d-%H%M%S')}"; os.rename(out, aside); say(f"  The folder from an earlier try was renamed to {aside} (delete it when you like).")
            say("  Unzipping it. This can take a few minutes...")
            safe_extract(src, out, r"^\$SystemUpdate/"); fixed("unzipped OSU1 into $SystemUpdate/")
    show_tree(out)
    if a.to: copy_to_drive(out, a.to, d["fs"], a.format, a.confirm)
    else:
        say(f"\nIt goes on {'an' if dev == 'xbox' else 'a'} {' or '.join(FSNAME[f] for f in d['fs'])} stick: everything inside that folder, at the TOP LEVEL of the stick."); show_drives(d["fs"])
    steps(dev)
    say(f"\nNext: {'eject the stick' if a.to else 'copy what is inside that folder to the stick, eject it'}, plug it into the console, then follow the steps above from number 1.")


def main(argv):
    import argparse
    ap = argparse.ArgumentParser(description="Console system reinstall")
    ap.add_argument("device", nargs="*"); ap.add_argument("--file"); ap.add_argument("--out"); ap.add_argument("--to")
    ap.add_argument("--format", choices=("vfat", "exfat", "ntfs")); ap.add_argument("--confirm"); ap.add_argument("--probe", action="store_true")
    a = ap.parse_args(argv)
    dev = which(" ".join(a.device))
    say("Unbrick console system reinstall" + (" (prepare)" if MODE == "auto" else " (steps only, nothing is downloaded or changed)"))
    if not dev:
        old = next((v for rx, v in OLDER.items() if re.search(rx, " ".join(a.device).lower())), None)
        if old: say(f"{old[0]} is too old for this tool: the newer consoles' file would be the wrong one. The maker's own help: {old[1]}"); return 1
        say("Next: type which console you have (ps5, ps4, xbox or switch), then press Show steps.\n"
            "Not sure? Look for a label underneath or on the back. PS5 starts CFI, PS4 starts CUH. Every model of the same console uses the same file."); return 1
    try:
        if MODE == "auto": prepare(dev, a)
        else:
            steps(dev)
            say("\nNext: " + ("try the steps above in order." if dev == "switch" else "press Prepare. It gets the official file and lays it out for the stick. Nothing on the console changes until you do the steps above."))
    except Stop as e:
        say(f"\nSTOPPED: {e}"); return 1
    except Exception as e:   # no internet, a full disk, a broken zip
        why = "couldn't reach the maker's site. Check the internet connection" if isinstance(e, (urllib.error.URLError, ConnectionError, TimeoutError)) else \
              f"this didn't finish ({getattr(e, 'strerror', None) or e.__class__.__name__}). Check the internet connection and the free space"
        say(f"\nSTOPPED: {why}, then press Prepare again. Nothing on the console was changed."); return 1
    return 0


if __name__ == "__main__":
    rc = main(sys.argv[1:]); sys.stdout.flush(); os._exit(rc)  # _exit: never wait on a drive that stopped answering
