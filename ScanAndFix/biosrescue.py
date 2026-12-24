#!/usr/bin/env python3
"""Unbrick failed BIOS update rescue: a PC or motherboard that died during a BIOS update (black screen, fans spin,
lights on, nothing on screen) recovered with the maker's own recovery method and a USB stick.

BIOS files are per-model and behind each maker's model search, so Unbrick gives the official page for your exact model,
says which file to pick, and then renames and places the file you downloaded (found in Downloads) exactly as the
recovery needs it.

  biosrescue.py BRAND MODEL [--file F] [--name ASUSNAME.CAP] [--out FOLDER] [--to /Volumes/STICK [--format vfat --confirm "NAME SIZE"]]
  e.g.  biosrescue.py dell 7XQ1234 (service tag)  |  biosrescue.py msi MAG B550 TOMAHAWK  |  biosrescue.py gigabyte B550 AORUS ELITE V2
MODE=scan (Show steps) explains only. MODE=auto (Prepare) lays out the file into a folder.
"""
import os, re, sys, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rescuekit import *  # noqa

q = urllib.parse.quote
WARN = ("USE THE BIOS FOR YOUR EXACT MODEL ONLY (and for a motherboard, the exact revision). A wrong BIOS can kill the board for good.\n"
        "Keep it plugged into mains power the whole time (laptops: charger in AND battery fitted). Never switch off during the flash.")
BR = {
 "dell": dict(name="Dell", page=lambda m: f"https://www.dell.com/support/home/product-support/servicetag/{q(m)}/drivers" if re.fullmatch(r"[A-Z0-9]{7}", m)
                                          else "https://www.dell.com/support/home/ (enter your Service Tag) > Drivers & Downloads > Category: BIOS",
     where="The Service Tag (7 characters) is on the sticker underneath the laptop / on the back of the desktop.",
     pick="Drivers & Downloads > Category BIOS > the newest BIOS (a .exe file, e.g. Latitude_7420_1.30.0.exe).",
     file=r"^[A-Za-z0-9-]+_[A-Za-z0-9_-]*\d+\.\d+\.\d+\.exe$", dest=lambda f: "BIOS_IMG.rcv",
     how="""Dell BIOS Recovery (documented by Dell for computers with BIOS Recovery 2/3, most made since 2015):
  Stick: FAT32. Copy the downloaded .exe to its TOP LEVEL renamed to BIOS_IMG.rcv (Prepare does this).
  1. Turn the computer off. Laptops: plug in the charger (battery fitted).
  2. Plug in the stick. Hold Ctrl + Esc, then plug in the power / press power. Let go when the BIOS Recovery screen appears.
  3. Choose 'Reset NVRAM' if offered (recommended), then 'Recover BIOS'. Confirm; it flashes and restarts.
  If the Recovery screen never appears, your model may not support it: check Dell's article 'BIOS Recovery options' for your model,
  or contact Dell support."""),
 "hp": dict(name="HP", page=lambda m: f"https://support.hp.com/gb-en/drivers (enter {m} or the serial number)",
     where="The sticker under the laptop / behind the desktop: 'Product' (e.g. 4P5Y8EA) and the model name (e.g. HP EliteBook 840 G8).",
     pick="Software and drivers > BIOS > the newest BIOS 'sp' file (e.g. sp142321.exe). Run it on any working Windows PC and choose "
          "'Create Recovery USB flash drive': HP's own program makes the stick (it holds HP\\BIOS\\Current, \\New and \\Previous).",
     file=r"\.(bin|sig)$", dest=None,
     how="""HP BIOS recovery (HP Sure Start / BIOS emergency recovery, most HP business and consumer models since about 2014):
  1. First try WITHOUT a stick: HP keeps a backup copy. Turn it off, plug in the charger.
     Laptops: hold Windows + B, then press and hold power for 2-3 seconds; let go of power, keep Win+B held until the screen lights or it beeps.
     Desktops: some use Windows + V instead of Windows + B (see your model's manual).
  2. If that doesn't work: use a stick made by HP's sp file ('Create Recovery USB flash drive') on a working Windows PC, FAT32.
     It holds HP\\BIOS\\Current\\<model>.bin (+ .sig). Plug it in and repeat step 1: the BIOS reads it from the stick.
  Unbrick can lay out the .bin and .sig in HP\\BIOS\\Current if you already extracted them (Prepare with --file).
  A flashing Caps Lock / Num Lock light pattern is an HP error code: count the blinks and look them up on HP's 'blink codes' page."""),
 "lenovo": dict(name="Lenovo", page=lambda m: f"https://pcsupport.lenovo.com/search?query={q(m)}",
     where="The sticker under the laptop: 'MTM' / Type (e.g. 20XW) and serial (S/N). Or the box.",
     pick="Drivers & Software > BIOS/UEFI > the BIOS Update. Read that file's README: it says whether your model has crisis recovery and what to name the file.",
     file=None, dest=None,
     how="""Lenovo: the documented method depends on the model, so check the README that comes with your model's BIOS update.
  Some IdeaPad/Legion/Yoga models: 'BIOS crisis recovery': a FAT32 stick with the file named as the README says, then hold Fn + R
  while plugging in the charger. The Novo button (pinhole beside the power socket) opens the Novo menu (BIOS Setup, Boot Menu,
  System Recovery); it helps when the BIOS still runs but not when the screen stays black.
  ThinkPads: no user crisis recovery is documented; contact Lenovo support. If unsure, check the maker's manual for your model."""),
 "asus": dict(name="ASUS", page=lambda m: f"https://www.asus.com/support/search-result/?searchType=products&searchKey={q(m)}",
     where="Motherboard: printed on the board between the slots (e.g. ROG STRIX B550-F GAMING) and on the box. Laptop: sticker underneath (e.g. UX425EA).",
     pick="Driver & Utility > BIOS & FIRMWARE > the BIOS (a .zip with a .CAP file and, for motherboards, BIOSRenamer.exe).",
     file=r"\.cap$|asus.*\.zip$", dest="asus",
     how="""ASUS motherboards with USB BIOS FlashBack (button on the back panel, documented in the manual):
  Stick: FAT32, MBR. The .CAP must be renamed: run BIOSRenamer.exe from the zip (it renames it, e.g. to SB550F.CAP), or use
  the name in your board's manual. Tell Unbrick the name with --name, and it places the file at the stick's TOP LEVEL.
  1. PC off but the PSU switched on and plugged in. Plug the stick into the USB port marked BIOS FlashBack (outlined on the back panel).
  2. Hold the FlashBack button 3 seconds until its light blinks 3 times, then let go. The light blinks while it flashes (a few minutes).
  3. When the light goes off, it's done. If it stays solid, the name or format is wrong.
ASUS laptops and boards without FlashBack: CrashFree BIOS 3: put the .CAP file (unchanged name) on a FAT32 stick; on a failed BIOS
  the board finds it at start-up and offers to restore. Check your manual for whether your model has it."""),
 "msi": dict(name="MSI", page=lambda m: f"https://www.msi.com/search/{q(m)}",
     where="Printed on the motherboard (e.g. MAG B550 TOMAHAWK) and on the box; the label near the PCIe slot gives the MS-7Cxx number.",
     pick="Support > BIOS > the newest BIOS (a .zip; inside a file like E7C91AMS.1D0).",
     file=r"^7[A-Z0-9]{3}v[0-9A-Z]{2,4}\.zip$|^E7[A-Z0-9]{3}[A-Z]{3}\.[A-Z0-9]{3}$", dest=lambda f: "MSI.ROM",
     how="""MSI Flash BIOS button (motherboards that have it, documented in the manual):
  Stick: FAT32. The BIOS file renamed to MSI.ROM at its TOP LEVEL (Prepare does this).
  1. Plug in the PSU (switched on), PC off. Plug the stick into the Flash BIOS port (marked on the back panel).
  2. Press the Flash BIOS button once. Its light flashes while it works (about 5 minutes); when it stops, it's done.
  If the light stays off or solid, re-check the name MSI.ROM and FAT32."""),
 "gigabyte": dict(name="GIGABYTE", page=lambda m: f"https://www.gigabyte.com/Search?kw={q(m)}",
     where="Printed on the motherboard (e.g. B550 AORUS ELITE V2) with its revision (rev. 1.0 / 1.1 / 1.2): the revision matters.",
     pick="Support > BIOS for YOUR revision > the newest BIOS (a .zip; inside a file like B550AORUSELITEV2.F16).",
     file=r"^mb_bios_.*\.zip$|\.F[0-9A-Z]{1,3}[a-z]?$", dest=lambda f: "GIGABYTE.bin",
     how="""GIGABYTE Q-Flash Plus (boards that have it, documented in the manual):
  Stick: FAT32. The BIOS file renamed to GIGABYTE.bin at its TOP LEVEL (Prepare does this).
  1. PC off, PSU on. Plug the stick into the white Q-Flash Plus / BIOS USB port on the back panel.
  2. Press the Q-Flash Plus button. Its light flashes while it updates (several minutes) and stops when done.
  Boards with two BIOS chips (DualBIOS) often recover on their own from the backup chip after a few restarts."""),
 "asrock": dict(name="ASRock", page=lambda m: f"https://www.asrock.com/support/index.asp?cat=BIOS (choose {m})",
     where="Printed on the motherboard (e.g. B550M-ITX/ac) and on the box.",
     pick="Support > BIOS > the newest 'Instant Flash' BIOS (a .zip; inside a file like B550M-ITXac(2.10)ROM).",
     file=r"ROM(\.zip)?$|\.rom$", dest=lambda f: "creative.rom",
     how="""ASRock BIOS Flashback (boards that have it, documented in the manual):
  Stick: FAT32. The BIOS file renamed to creative.rom at its TOP LEVEL (Prepare does this).
  1. PC off, PSU on. Plug the stick into the BIOS Flashback port on the back panel.
  2. Hold the BIOS Flashback button about 3 seconds until the light blinks. It blinks while flashing; when it goes off, it's done."""),
 "acer": dict(name="Acer", page=lambda m: f"https://www.acer.com/gb-en/support (enter {m} or the serial/SNID)",
     where="The sticker under the laptop: Model (e.g. N20C5) and SNID / serial number.",
     pick="Drivers and Manuals > BIOS/Firmware > the newest BIOS.",
     file=None, dest=None,
     how="""Acer: a crisis recovery is documented only for some (mostly older) models, and the file name differs per model.
  Check the maker's manual or the BIOS download's readme for your model. If it isn't documented, contact Acer support:
  don't try guessed file names or key combinations."""),
}


def steps(b, model):
    d = BR[b]; say(f"\n=== {d['name']} {model}: failed BIOS update rescue ===\n{WARN}\n")
    say(f"Find the exact model: {d['where']}")
    say(f"Official BIOS page: {d['page'](model)}")
    say(f"Which file: {d['pick']}\n")
    say(d["how"])


def bios_from_zip(src, rx, out):
    m = zip_members(src, rx)
    if len(m) != 1: raise Stop(f"Expected one BIOS file inside the zip, found {len(m)}. Pick the file by hand with --file.")
    return safe_extract(src, out + "-unzip", re.escape(m[0]) + "$")[0]


def prepare(b, model, a):
    d = BR[b]; out = a.out or default_out("bios", f"{b}-{model}")
    if b == "hp":
        files = a.file.split(",") if a.file else []
        if not files: steps(b, model); raise Stop("For HP, let HP's own sp file make the stick ('Create Recovery USB flash drive' on a Windows PC). "
                                                  "If you already extracted the .bin and .sig, Prepare with --file x.bin,x.sig.")
        for f in files: place(f.strip(), out, "HP/BIOS/Current/" + os.path.basename(f.strip()))
    elif not d["dest"]:
        steps(b, model); raise Stop(f"{d['name']} doesn't document one recovery file layout for all models. Follow the steps above or contact {d['name']}.")
    else:
        src = a.file or find_download(d["file"])
        if not src:
            steps(b, model); raise Stop(f"No {d['name']} BIOS file found in Downloads. Download it from the official page above, then press Prepare again.")
        say(f"  Using {src}. Check it is for {model} exactly.")
        if b == "asus":
            cap = bios_from_zip(src, r"\.cap$", out) if src.lower().endswith(".zip") else src
            name = a.name or os.path.basename(cap)
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}\.CAP", name, re.I): raise Stop("--name should look like SB550F.CAP (the name BIOSRenamer gives).")
            if not a.name: say("  Kept the original .CAP name (right for CrashFree BIOS 3). For USB BIOS FlashBack, add --name with the BIOSRenamer name.")
            place(cap, out, name)
        else:
            rx = {"msi": r"(^|/)E7[A-Z0-9]{3}[A-Z]{3}\.[A-Z0-9]{3}$", "gigabyte": r"\.F[0-9A-Z]{1,3}[a-z]?$", "asrock": r"ROM$|\.rom$"}.get(b)
            f = bios_from_zip(src, rx, out) if (rx and src.lower().endswith(".zip")) else src
            size = os.path.getsize(f)
            if b != "dell" and not (4 * MB <= size <= 64 * MB): raise Stop(f"{os.path.basename(f)} is {hsize(size)}; a motherboard BIOS is 8-32 MB. Not used.")
            place(f, out, d["dest"](f))
        shutil.rmtree(out + "-unzip", ignore_errors=True)
    show_tree(out)
    steps(b, model); say()
    if a.to: copy_to_drive(out, a.to, ("vfat",), a.format, a.confirm); say(f"\nNext step: put the stick in the {d['name']} computer and follow the numbered steps above.")
    else:
        show_drives(("vfat",))
        say(f"\nNext step: copy everything inside the folder {out} to the top of an empty FAT32 stick, then follow the numbered steps above.")


def main(argv):
    import argparse
    ap = argparse.ArgumentParser(description="Failed BIOS update rescue")
    ap.add_argument("words", nargs="*"); ap.add_argument("--file"); ap.add_argument("--name"); ap.add_argument("--out"); ap.add_argument("--to")
    ap.add_argument("--format", choices=("vfat",)); ap.add_argument("--confirm")
    a = ap.parse_args(argv)
    words = " ".join(a.words).split()
    say("Unbrick failed BIOS update rescue" + (" (prepare)" if MODE == "auto" else " (steps only, nothing is changed)"))
    b = words[0].lower() if words else None
    if b not in BR:
        say("Type the brand then the exact model, e.g. 'dell 7XQ1234' (service tag), 'hp EliteBook 840 G8', 'lenovo 20XW', 'asus ROG STRIX B550-F GAMING',")
        say("'msi MAG B550 TOMAHAWK', 'gigabyte B550 AORUS ELITE V2', 'asrock B550M-ITX/ac', 'acer N20C5'. The model is on the sticker, the board or the box."); return 1
    model = " ".join(words[1:]).upper()
    if not model: say(f"Now add the exact model. {BR[b]['where']}"); return 1
    try:
        if MODE == "auto": prepare(b, model, a)
        else:
            steps(b, model)
            say("\nNext step: " + ("download that file into your Downloads folder on a computer that works, then press Prepare: Unbrick names it and lays it out." if BR[b]["dest"]
                                  else f"follow the steps above. If they don't match your computer, ask {BR[b]['name']} support before trying anything else."))
    except Stop as e:
        say(f"\nSTOPPED: {e}"); return 1
    except OSError as e:
        say(f"\nSTOPPED: a file couldn't be read or written ({e.strerror or 'unknown reason'}). Check the file name, and that the stick is plugged in, not full and not locked."); return 1
    return 0


if __name__ == "__main__":
    rc = main(sys.argv[1:]); sys.stdout.flush(); os._exit(rc)  # _exit: never wait on a drive that stopped answering
