#!/usr/bin/env python3
"""Unbrick TV firmware rescue: put the maker's own firmware for YOUR TV model on a USB stick, in the exact layout the TV reads.

TV makers only publish firmware behind a per-model search, so Unbrick opens the right official page for your model,
tells you exactly which file to pick, then lays out the file you downloaded (it finds it in Downloads).

  tvrescue.py BRAND MODEL [--file F] [--out FOLDER] [--to /Volumes/STICK [--format vfat --confirm "NAME SIZE"]]
  e.g.  tvrescue.py samsung UE55TU7100   |   tvrescue.py lg OLED55C14LB   |   tvrescue.py philips 55PUS8506/12
MODE=scan (Show steps) explains only. MODE=auto (Prepare) lays out the downloaded file into a folder.
"""
import os, re, sys, time, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rescuekit import *  # noqa

q = urllib.parse.quote
BR = {
 "samsung": dict(name="Samsung", fs=("vfat",),
     page=lambda m: f"https://www.samsung.com/uk/support/search/?searchvalue={q(m)}",
     where="Back label sticker ('Model Code', e.g. UE55TU7100KXXU), or Settings > Support > About This TV.",
     pick="Model page > Manuals & Software (or 'Downloads') > Firmware > 'Upgrade File (USB type)'. It is a .zip (older models: a .exe).",
     file=r"^T-[A-Z0-9]{7,}[^ ]*\.(zip|exe)$|^upgrade.*\.zip$", inside=r"^T-[A-Z0-9]+/"),
 "lg": dict(name="LG", fs=("vfat", "ntfs"),
     page=lambda m: "https://www.lg.com/uk/support/software-firmware",
     where="Back label (e.g. OLED55C14LB, 43UQ75006LF), or Settings > All Settings > Support > TV Information.",
     pick="On that page search your model, then pick the 'Firmware' / 'Software File' download. It is a .zip with one .epk inside.",
     file=r"\.epk$|^(LG|[0-9]{2}[A-Z]{2}).*\.zip$|^(OLED|NANO|QNED|webOS).*\.zip$", inside=r"\.epk$"),
 "sony": dict(name="Sony", fs=("vfat",),
     page=lambda m: f"https://www.sony.co.uk/electronics/support/search/{q(m)}",
     where="Back label ('Model' e.g. KD-55X85J), or Settings > System > About > Model name.",
     pick="Model support page > Software & Downloads > the TV software update. READ that page's own instructions: Sony's USB layout differs by model.",
     file=r"^(update|sony[-_ ]|FW|KD-|XR-|KE-|BRAVIA).*\.(zip|pkg|bin)$", inside=None),
 "philips": dict(name="Philips (TP Vision)", fs=("vfat",),
     page=lambda m: "https://www.philips.co.uk/c-w/support-home/televisions",
     where="Back label (e.g. 55PUS8506/12; include the /12), or Settings > All settings > Update software > Current software info.",
     pick="Search your model on that page > Software updates > 'Firmware upgrade'. The .zip contains autorun.upg.",
     file=r"^(Q|TPM|TPN|UPG|.*autorun).*\.(zip|upg)$|autorun\.upg$", inside=r"(^|/)autorun\.upg$"),
 "tcl": dict(name="TCL", fs=("vfat",), page=lambda m: "https://www.tcl.com/uk/en/support-tv",
     where="Back label (e.g. 55C805K), or Settings > System > About.",
     pick="TCL publishes USB firmware only for some models (support page > your model > Downloads). If there is no firmware file, contact TCL support.",
     file=None),
 "hisense": dict(name="Hisense", fs=("vfat",), page=lambda m: "https://hisense.co.uk/support/",
     where="Back label (e.g. 55A6KTUK), or Settings > Support > System Info.",
     pick="Hisense does not publish firmware for most models; their support sends a USB file for your exact model/serial. Contact Hisense support.",
     file=None),
}
ALIAS = {"tpvision": "philips", "bravia": "sony", "webos": "lg", "tizen": "samsung"}


def steps(b, model, ready=False):
    """ready: the file is already here, so how to find it is left out."""
    d = BR[b]; say(f"\n=== {d['name']} TV {model}: what to do ===")
    if not ready:
        say(f"Find the exact model: {d['where']}")
        say(f"Official download page: {d['page'](model)}")
        if d["file"]: say(f"Which file: {d['pick']}")
        say("Use ONLY the file for your exact model code (the region letters matter). A wrong file can stop the TV working for good.")
    say("")
    if b == "samsung":
        say("""Stick: FAT32. Unzip the download into the TOP LEVEL of the stick: you get a folder named like T-KTMDEUC (Prepare does this).
Steps (Samsung's documented USB update):
  1. TV on. Plug the stick into the TV's USB port.
  2. Settings > Support > Software Update > Update Now. It finds the file on the stick; choose Yes.
  3. Don't turn the TV off or unplug the stick until it restarts by itself.
If the TV boot-loops or never shows the menu: Samsung does not document a USB method for a TV that can't reach its menu.
  First unplug it from the wall for 60 seconds, then try again. If it still loops, contact Samsung support (it's a repair).""")
    elif b == "lg":
        say("""Stick: FAT32 (or NTFS). At its TOP LEVEL a folder named LG_DTV (capital letters, underscore), with the .epk file inside.
  Prepare makes that layout. Don't put anything else in LG_DTV.
Steps (LG's documented USB update):
  1. TV on. Plug the stick into the TV's USB port.
  2. After a few seconds a pop-up offers the update: choose Install / Execute. If nothing appears, unplug and replug the stick.
  3. Don't turn the TV off or unplug the stick until it restarts.
If the TV boot-loops or the update pop-up never appears: LG does not document a USB method for a TV that can't start.
  Unplug from the wall for 60 seconds and retry; if it still loops, contact LG support.""")
    elif b == "sony":
        say("""Stick: FAT32. Sony's layout depends on the model: most Android/Google TVs read the update file at the stick's TOP LEVEL
  (Prepare puts the unzipped files there), but follow the instructions on your model's download page if they say otherwise.
Steps (Sony's documented USB update):
  1. TV on. Plug the stick in. A message offers the update (or HOME > Settings > System > About > System software update).
  2. Confirm; the LED blinks while it updates. Don't unplug anything until it restarts.
If the TV boot-loops (red LED blinking a pattern, Sony logo looping): Sony does not document a USB recovery for that.
  Unplug the TV for 2 minutes, then hold the TV's power button and see whether it starts. Otherwise contact Sony support
  and tell them how many times the red LED blinks.""")
    elif b == "philips":
        say("""Stick: FAT32. The file autorun.upg goes at the TOP LEVEL of the stick (no folder). Prepare unzips it there.
Steps (Philips/TP Vision's documented USB update):
  1. TV on. Plug the stick in; the TV detects autorun.upg and offers the update (or Settings > Update software > USB).
  2. Confirm. The screen may go black for minutes. Don't unplug the TV or stick until it restarts.
If the TV won't start: some Philips models start the update from autorun.upg when they power up with the stick in.
  Only try this if your model's firmware instructions (the PDF on the download page) say so; otherwise contact Philips TV support.""")
    else:
        say(f"""{d['name']}: {d['pick']}
If they give you a file, Unbrick can lay it out: Prepare with --file, but use the folder layout their instructions state.
For a boot-looping {d['name']} TV, unplug it for 60 seconds, then contact {d['name']} support: there is no documented self-service method.""")


def find_firmware(d):
    """Newest download that really holds this maker's firmware. The names are loose, so other zips are passed over."""
    hits = []
    for folder in downloads_dirs():
        try: hits += [os.path.join(folder, n) for n in os.listdir(folder) if re.search(d["file"], n, re.I)]
        except OSError: pass
    good = [p for p in hits if os.path.isfile(p) and os.path.getsize(p) > 20 * MB and not (d["inside"] and p.lower().endswith(".zip") and zipfile.is_zipfile(p) and not zip_members(p, d["inside"]))]
    return max(good, key=os.path.getmtime) if good else None


def prepare(b, model, a):
    d = BR[b]
    if not d["file"] and not a.file:
        steps(b, model); raise Stop(f"{d['name']} doesn't publish a USB firmware file for most TVs. Next: contact {d['name']} support (page above) and give them the model.")
    src = a.file or find_firmware(d)
    if a.file and not os.path.isfile(a.file): raise Stop(f"There is no file at {a.file}.")
    if src and src.lower().endswith(".zip") and not zipfile.is_zipfile(src):
        raise Stop(f"{src} is damaged or only partly downloaded. Delete it and download it again from the maker's page:\n  {d['page'](model)}")
    if not src:
        steps(b, model)
        raise Stop(f"there is no {d['name']} firmware file in your Downloads folder yet. Next: download it from the page above, leave it in Downloads, then press Prepare again.")
    say(f"  Using {src}")
    say(f"  CHECK THIS YOURSELF: it must be the file for {model} exactly. Unbrick can't tell the model from the file, and firmware for")
    say("  another model can stop the TV working for good.")
    out = a.out or default_out("tv", f"{b}-{model}")
    if os.path.isdir(out) and os.listdir(out):   # firmware from an earlier try must not get mixed with this one
        if a.out: raise Stop(f"{out} already has files in it. Choose a new, empty folder so old firmware can't get mixed in.")
        old = f"{out}-old-{time.strftime('%Y%m%d-%H%M%S')}"; os.rename(out, old); say(f"  The folder from an earlier try was renamed to {old} (delete it when you like).")
    if a.to and not a.format and os.path.isdir(a.to):
        left = [n for n in os.listdir(a.to) if n.upper().startswith("T-") or n.upper() == "LG_DTV" or n.lower() == "autorun.upg"]
        if left: raise Stop(f"The stick already has TV firmware on it ({', '.join(left[:3])}). Take that off first so the TV can't pick the wrong file. Nothing was copied.")
    low = src.lower()
    if b == "samsung":
        if low.endswith(".exe"): raise Stop("Older Samsung firmware is a self-extracting .exe: run it on a Windows PC, then copy the T-xxxx folder it makes to the stick's top level.")
        if not zip_members(src, d["inside"]): raise Stop("There is no T-xxxx folder in that zip, so it isn't Samsung TV firmware for a USB stick. "
                                                         "On the download page pick 'Upgrade File (USB type)' for your exact model.")
        say("  Unzipping it..."); safe_extract(src, out); fixed("unzipped the Samsung firmware, ready for the stick")
    elif b == "lg":
        if low.endswith(".epk"): place(src, out, "LG_DTV/" + os.path.basename(src))
        else:
            e = zip_members(src, r"\.epk$")
            if len(e) != 1: raise Stop("That zip doesn't contain exactly one .epk file, so it isn't LG TV firmware.")
            tmp = out + "-unzip"; p = safe_extract(src, tmp, r"\.epk$")[0]
            place(p, out, "LG_DTV/" + os.path.basename(p)); shutil.rmtree(tmp, ignore_errors=True)
    elif b == "philips":
        if low.endswith(".upg"): place(src, out, "autorun.upg")
        else:
            e = zip_members(src, r"(^|/)autorun\.upg$")
            if not e: raise Stop("That zip has no autorun.upg inside, so it isn't Philips TV firmware.")
            tmp = out + "-unzip"; p = safe_extract(src, tmp, r"(^|/)autorun\.upg$")[0]
            place(p, out, "autorun.upg"); shutil.rmtree(tmp, ignore_errors=True)
    else:
        if zipfile.is_zipfile(src): safe_extract(src, out); fixed("unzipped the firmware, ready for the stick")
        else: place(src, out, os.path.basename(src))
        say("  Check this layout against the instructions on your model's download page.")
    show_tree(out)
    if a.to: copy_to_drive(out, a.to, d["fs"], a.format, a.confirm)
    else:
        say(f"\nIt goes on an empty {FSNAME[d['fs'][0]]} stick: everything inside that folder, at the TOP LEVEL of the stick.")
        show_drives(d["fs"])
    steps(b, model, True)
    say(f"\nNext: check the file is for {model} exactly, {'' if a.to else 'copy what is inside that folder to the stick, '}then follow the steps above from number 1.")


def main(argv):
    import argparse
    ap = argparse.ArgumentParser(description="TV firmware rescue")
    ap.add_argument("words", nargs="*"); ap.add_argument("--file"); ap.add_argument("--out"); ap.add_argument("--to")
    ap.add_argument("--format", choices=("vfat", "exfat", "ntfs")); ap.add_argument("--confirm")
    a = ap.parse_args(argv)
    words = " ".join(a.words).split()
    say("Unbrick TV firmware rescue" + (" (prepare)" if MODE == "auto" else " (steps only, nothing is changed)"))
    b = ALIAS.get(words[0].lower(), words[0].lower()) if words else None
    if b not in BR:
        say("Type the brand then the model, e.g. 'samsung UE55TU7100', 'lg OLED55C14LB', 'sony KD-55X85J', 'philips 55PUS8506/12', 'tcl 55C805K', 'hisense 55A6KTUK'.")
        say("The model is on the sticker on the back of the TV, and usually in Settings > Support/About."); return 1
    model = " ".join(words[1:]).upper()
    if not model:
        say(f"Next: add the model after the brand. Where to find it: {BR[b]['where']}"); return 1
    try:
        if MODE == "auto": prepare(b, model, a)
        else:
            steps(b, model)
            say("\nNext: " + ("unplug the TV at the wall for 60 seconds first. If it is still stuck, " + ("download the file from the page above, leave it in Downloads, then press Prepare." if BR[b]["file"]
                               else f"contact {BR[b]['name']} support.")))
    except Stop as e:
        say(f"\nSTOPPED: {e}"); return 1
    except Exception as e:   # a full disk, a broken zip
        say(f"\nSTOPPED: this didn't finish ({getattr(e, 'strerror', None) or e.__class__.__name__}). The download may be damaged or the disk full: "
            "check the free space, download the file again and retry. Nothing on the TV was changed."); return 1
    return 0


if __name__ == "__main__":
    rc = main(sys.argv[1:]); sys.stdout.flush(); os._exit(rc)  # _exit: never wait on a drive that stopped answering
