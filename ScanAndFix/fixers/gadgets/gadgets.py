#!/usr/bin/env python3
"""Unbrick gadgets fixer: memory cards from game consoles, cameras, dash cams, drones, 3D printers and the
Steam Deck. Finds the card, tells what device it came from by its folder layout, checks and repairs it with a
backup taken first, then does the device's own fixes.  Mac, Linux / Raspberry Pi and Windows; standard library only.

  gadgets.py                      find every card and check it (MODE=scan: change nothing; MODE=auto: safe fixes)
  gadgets.py detect               list the cards plugged in and which device each one is from
  gadgets.py card                 file system check and repair only
  gadgets.py switch               Nintendo Switch card: repair, archive-flag fix, Mac junk files
  gadgets.py camera [--to DIR]    GoPro / camera / dash cam / drone: repair, check every video, copy broken ones
  gadgets.py printer              3D printer card: FAT32, 4 KB clusters, firmware files on it
  gadgets.py printer firmware FILE [--sha256 HASH]   check a firmware download and put it on the card correctly
  gadgets.py printer format --yes-format             FAT32 with 4 KB clusters (files are copied off and back)
  gadgets.py klipper [--root DIR] check printer.cfg; put back the last good copy Klipper kept if it is broken
  gadgets.py deck [image FILE]    Steam Deck card check, recovery image check, recovery steps
  gadgets.py hw [what]            hardware workarounds (display, RAM, disk, battery, heat, clock): see hwfix.sh/.ps1
  gadgets.py undo [RUN] [--device DEV]   put back everything one run changed (latest run if not given)
  gadgets.py runs                 list the runs that can be undone

Choose a card with --device /dev/sdb1 | disk4s1 | E:   or --root /Volumes/CARD   or --image card.img
"""
import os, re, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cardcore as C          # noqa: E402
import fatfs, klipper, media  # noqa: E402
from cardcore import say, found, fixed, warn, note, tip, step, ask, Stop, hsize, clean  # noqa: E402

KIND_WORD = {
    "switch": "Nintendo Switch card", "gopro": "GoPro card", "dji": "DJI drone card", "dashcam": "dash cam card",
    "camera": "camera card", "printer": "3D printer card", "klipper": "Klipper printer's system card",
    "steamdeck": "Steam Deck game card", "unknown": "memory card",
}
OFFICIAL = {
    "switch": "Nintendo support (support.nintendo.com): 'microSD card errors' and 'transfer data between microSD cards'",
    "gopro": "GoPro support (gopro.com/help): 'SD card error' and camera firmware updates",
    "dji": "DJI support (dji.com/support) and the DJI Fly app",
    "creality": "Creality's download centre (creality.com/pages/download) and wiki (wiki.creality.com) only",
    "klipper": "Klipper documentation (klipper3d.org)",
    "steamos": "Valve's Steam Deck Recovery Instructions (help.steampowered.com/en/faqs/view/1B71-EDF2-EB6D-2BB3)",
}
DASHCAM_DIRS = {"normal", "event", "parking", "emer", "emergency", "protected", "ro", "locked", "blackvue", "evt",
                "100event", "100video", "100park", "manual", "recorder", "carDV".lower(), "dvr", "nor", "lock"}
DASHCAM_FILE = re.compile(r"^(\d{8}_\d{6}_[NEPMI][FRP]?|\d{4}_\d{4}_\d{6}_\d{3}[A-Z]{0,2}|NO\d{8}-\d{6}|EV\d{8}-\d{6}|"
                          r"FILE\d{6}-\d{6}|\d{14}_\d+|REC\d{4}|MOVI\d{4})\.(mp4|mov|avi|ts)$", re.I)
JUNK = {".ds_store", ".apdisk"}      # plus every ._ file. (.fseventsd, .Spotlight-V100, .Trashes: macOS remakes them; harmless)
MAC_DIRS = {".spotlight-v100", ".fseventsd", ".trashes", ".temporaryitems"}


# ------------------------------------------------------------------ what device is this card from?

def classify(card, lister):
    root = {n.lower(): (d, n) for n, d, _ in lister.ls("")}
    def has_dir(n): return n in root and root[n][0]
    # Nintendo Switch: Nintendo/{Contents,save,Album}
    if has_dir("nintendo"):
        sub = {n.lower() for n, d, _ in lister.ls(root["nintendo"][1])}
        if sub & {"contents", "save", "album", "savemeta"}:
            extra = " (custom firmware files are also there)" if has_dir("atmosphere") or has_dir("emummc") else ""
            return "switch", "it has the Switch's Nintendo folder" + extra
    # Steam Deck game card: steamapps / libraryfolder.vdf
    if has_dir("steamapps") or "libraryfolder.vdf" in root or has_dir("steamlibrary"):
        return "steamdeck", "it holds a Steam library (steamapps)"
    # Klipper host system card (a Pi's system partition) or a K1's data folder
    if lister.root and klipper.find_configs([lister.root]):
        return "klipper", "it holds a Klipper printer.cfg"
    top_files = [n for n, d, _ in lister.ls("") if not d]
    dcim = [(n, d) for n, d, _ in lister.ls(root["dcim"][1])] if has_dir("dcim") else []
    dsub = [n for n, d in dcim if d]
    if any(re.match(r"^\d{3}GOPRO$", n, re.I) for n in dsub) or (has_dir("misc") and any(
            n.lower() == "version.txt" for n, d, _ in lister.ls(root["misc"][1]))):
        return "gopro", "it has GoPro's DCIM/100GOPRO folder"
    if any(re.match(r"^(\d{3}MEDIA|DJI_\d{3})$", n, re.I) for n in dsub):
        files = [] if not dsub else [n for n, d, _ in lister.ls("DCIM/" + dsub[0])]
        if any(n.upper().startswith("DJI_") for n in files) or any(re.match(r"^DJI_\d{3}$", n, re.I) for n in dsub):
            return "dji", "it has DJI's DCIM folder and DJI_ files"
    hints = set(root) & DASHCAM_DIRS
    if has_dir("dcim"): hints |= {n.lower() for n in dsub} & DASHCAM_DIRS
    for top in ("movie", "video", "record", "dcim/movie"):
        if lister.ls(top): hints |= {n.lower() for n, d, _ in lister.ls(top) if d} & DASHCAM_DIRS
    names = top_files + [n for n, d in dcim if not d]
    for sub in [x for x in ("movie", "video", "normal", "record", "dcim/movie") if x in root or x.startswith("dcim")][:3]:
        names += [n for n, d, _ in lister.ls(sub) if not d][:200]
    if len(hints) >= 1 and (len(hints) >= 2 or any(DASHCAM_FILE.match(n) for n in names)) or \
       sum(1 for n in names if DASHCAM_FILE.match(n)) >= 2:
        return "dashcam", "it has a dash cam's folders and file names"
    # 3D printer: G-code or firmware at the top (after the camera checks: dash cams also take firmware .bin files)
    if any(n.lower().endswith((".gcode", ".gco", ".g", ".bgcode")) for n in top_files) or \
       (not dsub and any(n.lower().endswith((".bin", ".cur")) and not n.startswith(".") for n in top_files)) or \
       any(n.lower().endswith(".img") and "ota" in n.lower() for n in top_files):
        return "printer", "it holds 3D-print files or printer firmware"
    if any(re.match(r"^\d{3}[A-Z0-9_]{5}$", n, re.I) for n in dsub):
        return "camera", "it has a camera's DCIM folder"
    return "unknown", ""


def detect_all(args):
    cards = []
    one = C.card_from_args(args.get("root"), args.get("device"), args.get("image"))
    for c in ([one] if one else C.find_cards()):
        lst = C.Lister(c)
        try:
            if any(n.lower() == "scanandfix" and d for n, d, _ in lst.ls("")): continue     # an Unbrick stick, not a card
            c.kind, c.why = classify(c, lst) if not args.get("kind") else (args["kind"], "chosen on the command line")
        finally:
            lst.close()
        cards.append(c)
    return cards


def describe(c):
    size = f", {hsize(c.size)}" if c.size else ""
    opened = "" if c.mount or c.image else ", not open on this computer"
    say(f"GADGET: {c.kind} | {c.name()} | {c.fs_word()}{size}{opened}")
    note(f"looks like a {KIND_WORD.get(c.kind, 'memory card')}" + (f": {c.why}" if c.why else ""))


# ------------------------------------------------------------------ file system step (every card)

def fs_step(c, s, args):
    if not (c.is_fat() or c.is_ext()):
        if c.fs in ("ntfs", "hfs", "apfs"):
            found(f"the {c.name()} is formatted {c.fs_word()}, which this kind of gadget can't read")
        return "skipped"
    st, issues = C.check_fs(c)
    if st == "clean":
        note(f"file system ({c.fs_word()}): no errors"); return "clean"
    if st == "unknown":
        note(f"file system: not checked ({'; '.join(issues)})"); C.TALLY["unchecked"].append(f"the {c.name()} file system wasn't checked ({'; '.join(issues)})"); return "unknown"
    found(f"the {c.name()} file system has errors: {'; '.join(issues)}")
    # a card from a recognised gadget is repaired automatically; any other drive only when a person says yes
    if ask(f"Repair the {c.name()}? (every area the repair can change is backed up first)", auto_ok=c.kind != "unknown", flag="--yes-repair"):
        return C.repair_fs(c, s, backup_cap=int(args.get("backup_cap", 1024)) * C.MB)
    return "problems"


# ------------------------------------------------------------------ Nintendo Switch

def _concat_dir(name, kids):
    """The Switch stores big files as a folder with the archive flag (parts 00, 01, ...). True if this is one."""
    if name.lower().endswith(".nca"): return True
    files = [k for k in kids if not k[1]]
    return bool(files) and len(files) == len(kids) and all(re.match(r"^\d{2}$", k[0]) for k in files)


def switch_step(c, s, args):
    if c.fs == "exfat":
        tip("exFAT cards work only after the Switch installs its free exFAT update; FAT32 always works.")
    elif not c.is_fat():
        found(f"a Switch can't read a {c.fs_word()} card; it needs FAT32 or exFAT"); return
    if c.mount and os.path.isdir(c.mount):
        _switch_junk(c, s)
    # Mac and Linux: written straight into the card's folder entries (backed up first). macOS doesn't show the FAT
    # archive flag reliably through chflags/stat, so the result couldn't be verified that way.
    if C.OS != "windows" or c.image or not (c.mount and os.path.isdir(c.mount)):
        _switch_archive_raw(c, s)
    else:
        _switch_archive_api(c, s)
    tip("If the Switch still shows a microSD error: power it off fully (hold Power 3 s > Power Options > Turn Off), "
        "reseat the card, and if asked, let the Switch 'repair' it. Nintendo's own Mac steps: " + OFFICIAL["switch"] + ".")
    tip("Moving to a bigger card? Copy the whole Nintendo folder; the data only works with the Switch that wrote it.")


def _switch_junk(c, s):
    """Mac copies add hidden ._ files and folders that the Switch chokes on. Moved to quarantine, never deleted."""
    hits = []
    top = c.mount
    for n in os.listdir(top):
        if n.lower() in JUNK or n.startswith("._"): hits.append(os.path.join(top, n))
    nin = next((os.path.join(top, n) for n in os.listdir(top) if n.lower() == "nintendo"), None)
    if nin:
        for r, ds, fs in os.walk(nin):
            for n in fs + ds:
                if n.startswith("._") or n.lower() in JUNK: hits.append(os.path.join(r, n))
            ds[:] = [d for d in ds if not d.startswith("._") and d.lower() not in JUNK]
    if not hits:
        note("no Mac helper files (._ files) on the card"); return
    found(f"{len(hits)} hidden Mac helper file(s) on the card (made by copying with a Mac; they can confuse the Switch)")
    if ask(f"Move the {len(hits)} Mac helper file(s) off the card into the stick's Quarantine?", auto_ok=True):
        n, why = 0, None
        for p in hits:
            if not os.path.lexists(p): continue          # inside a helper folder moved a moment ago
            try: s.move(p, "Mac helper file on a Switch card"); n += 1
            except Stop as e: why = why or str(e)
        if n: fixed(f"moved {n} Mac helper file(s) off the Switch card (undo puts them back)")
        if why: warn(f"{len(hits) - n} Mac helper file(s) stayed on the card: {why}")


def _switch_scan_raw(vol):
    nin = vol.find("Nintendo")
    if not nin: return []
    need = []
    for path, ent, kids in vol.walk(nin):
        info = [(k.name, k.is_dir) for k in kids]
        for k in kids:
            if not k.is_dir: continue
            try: sub = [(x.name, x.is_dir) for x in vol.listdir(k)]
            except fatfs.FsError: continue
            if _concat_dir(k.name, sub) and not (k.attr & fatfs.ATTR_ARCHIVE): need.append(k)
    return need


def _switch_archive_raw(c, s):
    if not C.is_admin() and not c.image and not (c.raw_path and os.access(c.raw_path, os.R_OK)):
        warn("checking the Switch archive flags needs administrator rights"); return
    state, act = None, None
    try:
        raw = fatfs.Raw(c.raw_path)
        vol = fatfs.Volume(raw, c.voloff)
        need = _switch_scan_raw(vol)
        raw.close()
        if not need:
            note("archive flags on the Switch's split files: all correct"); return
        found(f"{len(need)} of the Switch's split files have lost their 'archive' flag (happens when a Mac copies the "
              "Nintendo folder); the Switch then calls the card corrupted")
        if not ask(f"Set the archive flag on those {len(need)} folder(s)? (the changed parts of the card are backed up first)", auto_ok=True):
            return
        if not c.image: state = C.Mount.release(c.dev)
        act = act or {}                      # from here on the step is setting the flags, not looking
        raw = fatfs.Raw(c.raw_path, write=True)
        vol = fatfs.Volume(raw, c.voloff)
        need = _switch_scan_raw(vol)
        patches, odd = [], 0
        for k in need:
            try: patches.append(vol.attr_patch(k, k.attr | fatfs.ATTR_ARCHIVE))
            except fatfs.FsError: odd += 1        # an exFAT entry split over two clusters: left for the Switch's own repair
        if odd: warn(f"{odd} folder(s) are stored in a way Unbrick doesn't edit; the Switch's own repair can fix those")
        if not patches: raw.close(); return
        act = s.backup_sectors(raw, vol, fatfs.coalesce([(o - o % 512, ((o + len(b) + 511) // 512) * 512 - (o - o % 512))
                                                         for o, b in patches]))
        for o, b in patches: raw.write(o, b)
        s.seal_sectors(act, raw)
        left = len(_switch_scan_raw(fatfs.Volume(raw, c.voloff))) - odd
        raw.close()
        if left == 0: fixed(f"set the archive flag on {len(patches)} Switch folder(s); verified")
        else: warn(f"{left} folder(s) still have no archive flag")
    except fatfs.FsError as e:
        if act and act.get("rows") is not None: s.drop_if_unchanged(act, c.raw_path)
        warn(f"the Switch archive flags could not be {'set' if act is not None else 'checked'}: {e}")
    finally:
        C.Mount.restore(state)


def _switch_archive_api(c, s):
    nin = next((os.path.join(c.mount, n) for n in os.listdir(c.mount) if n.lower() == "nintendo"), None)
    if not nin: return
    need = []
    for r, ds, fs in os.walk(nin):
        for d in ds:
            p = os.path.join(r, d)
            try: kids = [(e.name, e.is_dir()) for e in os.scandir(p)]
            except OSError: continue
            if _concat_dir(d, kids):
                a, how = C.get_attr_api(p)
                if a is False: need.append((p, how))
    if not need:
        note("archive flags on the Switch's split files: all correct"); return
    found(f"{len(need)} of the Switch's split files have lost their 'archive' flag (happens when a Mac copies the "
          "Nintendo folder); the Switch then calls the card corrupted")
    if not ask(f"Set the archive flag on those {len(need)} folder(s)? (each change is logged for undo)", auto_ok=True): return
    ok = 0
    for p, how in need:
        s.attr(p, False, True, how)
        if C.set_attr_api(p, True, how) and C.get_attr_api(p)[0]: ok += 1
    if ok == len(need): fixed(f"set the archive flag on {ok} Switch folder(s); verified")
    else: warn(f"{len(need) - ok} folder(s) could not be changed" + (" (run Unbrick as administrator)" if not C.is_admin() else " (is the card's lock switch on?)"))


# ------------------------------------------------------------------ cameras, GoPro, drones, dash cams

def camera_step(c, s, args):
    if not (c.mount and os.path.isdir(c.mount)):
        note("open the card on this computer (or repair it first) to check the videos on it"); return
    vids, photos, broken, badphotos, locked = [], 0, [], 0, 0
    for r, ds, fs in os.walk(c.mount):
        ds[:] = [d for d in ds if not d.startswith(".")]
        rel = os.path.relpath(r, c.mount).lower()
        for n in fs:
            if n.startswith("._"): continue
            lo = n.lower()
            p = os.path.join(r, n)
            if lo.endswith(media.VIDEO) and not lo.endswith((".lrv", ".lrf")):
                vids.append(p)
                if any(x in rel.split(os.sep) for x in ("event", "emer", "protected", "ro", "locked", "lock", "evt")): locked += 1
            elif lo.endswith((".jpg", ".jpeg")):
                photos += 1
                if not _jpeg_ok(p): badphotos += 1
        if len(vids) > 50000: break
    for p in vids:
        st, why = media.check_video(p)
        if st != "ok": broken.append((p, st, why))
    note(f"{len(vids)} video(s) and {photos} photo(s) on the card" + (f"; {locked} protected event recording(s)" if locked else ""))
    if badphotos: warn(f"{badphotos} photo(s) are cut off or damaged")
    if not broken:
        if vids: note("every video has a complete structure")
    else:
        found(f"{len(broken)} video(s) are damaged: " + "; ".join(sorted({w for _, _, w in broken}))[:300])
        for p, st, why in broken[:20]:
            comp = media.companion(p)
            say(f"    {os.path.basename(p)}: {why}" + (" (the camera's low-resolution copy of it is fine)" if comp and media.check_video(comp)[0] == "ok" else ""))
        _rescue_broken(c, s, broken, args)
    if c.kind == "gopro":
        tip("GoPro's own repair works best for a cut-off recording: put the card back in the camera and switch it on. "
            "If it shows a repair (SOS / bandage) icon, press any button and wait. Do that before editing the file.")
        tip("Updates only from " + OFFICIAL["gopro"] + ".")
    elif c.kind == "dji":
        tip("Some DJI drones repair a cut-off video themselves: put the card back, power the drone on and wait a minute. "
            "Firmware only through the DJI Fly app or " + OFFICIAL["dji"] + ".")
    elif c.kind == "dashcam":
        tip("Dash cams wear cards out: use a 'high endurance' card and format it in the camera once a month.")
        if c.dev: tip("Clips missing or damaged again and again? Under Drives, \"Test this drive's real size\" shows whether the card is a fake.")


def _jpeg_ok(p):
    """False if the photo stops before its end mark. Many cameras write padding or a second small picture after that mark, so
    the last 128 KB are searched; the preview inside the header has a mark of its own, so the header is stepped over."""
    try:
        with open(p, "rb") as f:
            if f.read(2) != b"\xff\xd8": return False
            size = f.seek(0, 2); pos = 2
            for _ in range(200):
                f.seek(pos); h = f.read(4)
                if len(h) < 4: return False
                if h[0] != 0xFF or h[1] == 0xDA: break          # the picture itself starts here
                pos += 1 if h[1] == 0xFF else 2 + int.from_bytes(h[2:4], "big")
            f.seek(max(pos, size - 128 * 1024))
            return b"\xff\xd9" in f.read()
    except OSError:
        return False


def _rescue_broken(c, s, broken, args):
    """Copy damaged videos off the card (the originals stay untouched) and hand them to the broken-files fixer."""
    top = os.path.join(C.user_home(), "Unbrick-Recovered")
    dest = args.get("to") or os.path.join(top, f"{c.kind}-{time.strftime('%Y%m%d-%H%M%S')}")
    # copies an earlier run already made (same place on the card, same size, date and contents) are not made again
    done = {p: q for p, _, _ in broken for q in [_earlier_copy(p, c, top if not args.get("to") else dest)] if q}
    todo = [(p, st, w) for p, st, w in broken if p not in done]
    need = sum(os.path.getsize(p) for p, _, _ in todo if os.path.exists(p))
    probe = dest
    while probe and not os.path.isdir(probe) and os.path.dirname(probe) != probe: probe = os.path.dirname(probe)
    free = C.free_space(probe) or 0
    try: room = max(100 * C.MB, C.shutil.disk_usage(probe).total // 20)      # never fill the computer's own disk to the brim
    except OSError: room = 100 * C.MB
    if todo and need + room > free:
        warn(f"not enough space to copy the damaged videos ({hsize(need)} needed); choose a folder with --to"); return
    if done: note(f"{len(done)} of them were already copied off by an earlier run")
    if todo and not ask(f"Copy the {len(todo)} damaged video(s) ({hsize(need)}) to the computer for repair? (the card is not changed)", auto_ok=True):
        return
    lst = list(done.values())
    unread = 0
    for p, st, _ in todo:
        out = os.path.join(dest, os.path.relpath(p, c.mount))
        try:
            unread += media.copy_tolerant(p, out); lst.append(out)
            comp = media.companion(p)
            if comp: media.copy_tolerant(comp, os.path.join(dest, os.path.relpath(comp, c.mount)))
        except OSError:
            warn("one video could not be copied (the computer's disk may be full or read-only)")
    if not lst: return
    if todo and os.path.isdir(dest): listdir = dest
    else:          # everything was copied by an earlier run: the list goes into that run's folder
        p0, q0 = next(iter(done.items()))
        listdir = q0[:len(q0) - len(os.path.relpath(p0, c.mount))].rstrip(os.sep) or dest
    listfile = os.path.join(listdir, "broken-videos.txt")
    if not todo and C.MODE == "scan":
        if os.path.isfile(listfile): hand_on(listdir)
        return
    try:
        with open(listfile, "w", encoding="utf-8", errors="surrogateescape") as f: f.write("\n".join(lst) + "\n")
    except OSError:
        warn("the list of copied videos could not be written"); return
    C.chown_like_user(dest if os.path.isdir(dest) else listdir)
    if todo:
        fixed(f"copied {len(lst) - len(done)} damaged video(s) to the Unbrick-Recovered folder in your home folder" +
              (f" ({hsize(unread)} could not be read and was filled with blanks)" if unread else ""))
    hand_on(listdir)


def hand_on(folder):
    global HAND_ON
    HAND_ON = folder; note(f"the copies are in {folder}")


HAND_ON = None        # where damaged videos were copied to: the next step is to repair them there


def _earlier_copy(p, c, top):
    """Where an earlier run already copied this damaged video, or None. Same relative path, size and date, and the same
    first and last 1 MB (copies keep the card's date)."""
    try:
        st = os.stat(p); rel = os.path.relpath(p, c.mount)
        cands = [os.path.join(top, d, rel) for d in os.listdir(top)] + [os.path.join(top, rel)]
    except OSError:
        return None
    for q in cands:
        try:
            qs = os.stat(q)
            if qs.st_size != st.st_size or int(qs.st_mtime) != int(st.st_mtime): continue
            with open(p, "rb") as a, open(q, "rb") as b:
                if a.read(C.MB) != b.read(C.MB): continue
                if st.st_size > C.MB:
                    a.seek(-C.MB, 2); b.seek(-C.MB, 2)
                    if a.read() != b.read(): continue
            return q
        except OSError:
            continue
    return None


# ------------------------------------------------------------------ 3D printers (Creality and other Marlin boards)

def check_firmware_bin(path):
    """(ok, plain words). Marlin boards run ARM Cortex-M chips: the file must start with a valid vector table."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f: h = f.read(8)
    except OSError:
        return False, "the file can't be read"
    if h[:2] == b"PK": return False, "this is a .zip: unzip it and use the .bin inside (read the readme in the zip)"
    if size < 16 * 1024: return False, "the file is too small to be printer firmware (incomplete download?)"
    if size > 2 * 1024 * 1024: return False, "the file is too big for a printer board's firmware"
    import struct
    sp, reset = struct.unpack("<II", h)
    if 0x20000000 <= sp <= 0x20100000 and reset & 1 and 0x08000000 <= reset < 0x08200000:
        return True, "looks like firmware for the printer's main board (ARM Cortex-M)"
    if sp == 0 and reset == 0: return False, "the file starts with blanks (damaged download)"
    return False, "this doesn't look like main-board firmware (it may be screen firmware, a different board, or damaged)"


def printer_step(c, s, args):
    if c.fs == "exfat" or c.is_ext() or not c.is_fat():
        found(f"most 3D printers can't read a {c.fs_word()} card; it needs FAT32 (run: gadgets printer format --yes-format)")
    else:
        try:
            raw = fatfs.Raw(c.raw_path); v = fatfs.Volume(raw, c.voloff); raw.close()
            if v.kind != "FAT32":
                warn(f"the card is {v.kind}; printers work best with FAT32")
            elif v.csize != 4096:
                cs = f"{v.csize // 1024} KB" if v.csize >= 1024 else f"{v.csize}-byte"
                warn(f"the card uses {cs} clusters; Creality recommends FAT32 with 4 KB (4096-byte) clusters. "
                     "If the printer doesn't see files or won't flash firmware: gadgets printer format --yes-format")
            else:
                note("format: FAT32 with 4 KB clusters (what printers want)")
        except (fatfs.FsError, TypeError):
            note("cluster size: needs administrator rights to read")
    if c.size and c.size > 34 * 10 ** 9: warn("cards over 32 GB are not supported by many printer boards; an 8-32 GB card is safest")
    if not (c.mount and os.path.isdir(c.mount)): return
    top = [n for n in os.listdir(c.mount) if not n.startswith(".")]
    bins = [n for n in top if n.lower().endswith(".bin")]
    cur = [n for n in top if n.lower().endswith(".cur")]
    if cur: note(f"{', '.join(cur[:3])}: the printer renamed a firmware file after flashing it, so that flash did run")
    for n in bins:
        ok, why = check_firmware_bin(os.path.join(c.mount, n))
        (note if ok else warn)(f"{n}: {why}")
    if len(bins) > 1:
        found(f"{len(bins)} firmware files at the top of the card; the printer may flash the wrong one")
        # the newest file that really is firmware (a newer broken download must not win over a good one)
        keep = max(bins, key=lambda n: (check_firmware_bin(os.path.join(c.mount, n))[0], os.path.getmtime(os.path.join(c.mount, n))))
        if ask(f"Keep only {keep} (the newest one that is real firmware) and move the others to the stick's Quarantine?", auto_ok=True):
            for n in bins:
                if n != keep: s.move(os.path.join(c.mount, n), "extra firmware file on printer card")
            fixed(f"left one firmware file ({keep}) on the printer card")
    if bins or cur: printer_tips()


def printer_tips():
    tip("Creality Ender-3 V3 SE / V2 / Neo and other Marlin boards: put ONE firmware .bin at the top of a FAT32 card "
        "(4 KB clusters), printer off, insert, power on, wait 1-2 minutes. Many Creality boards skip a file with the same name as "
        "last time, so give it a new name (gadgets printer firmware does this). Screen firmware has its own steps: follow the readme "
        "inside Creality's download.")
    tip("Creality K1 / K1C / K1 Max / Ender-3 V3 KE (Klipper-based Creality OS): copy the official .img to the top of a FAT32 "
        "USB stick, plug it into the printer and confirm the update on its screen. If the screen is dead, use the recovery steps "
        "on Creality's wiki for your exact model.")
    tip("Firmware only from " + OFFICIAL["creality"] + "; match the exact model and main-board version printed on the board.")


def printer_firmware(c, s, fw, want_sha=None):
    if not fw or not os.path.isfile(fw): raise Stop("Give the firmware file you downloaded: gadgets printer firmware <file>")
    h = C.sha256_file(fw)
    say(f"  firmware file: {os.path.basename(fw)}, {hsize(os.path.getsize(fw))}, SHA-256 {h}")
    if want_sha:
        if want_sha.strip().lower() != h: raise Stop("The file's fingerprint doesn't match the one you gave: download it again from Creality's site.")
        note("fingerprint matches the one you gave")
    if fw.lower().endswith(".img"):
        if os.path.getsize(fw) < 10 * C.MB: raise Stop("That .img is too small to be a Creality OS update (incomplete download?).")
        ok, why = True, "a Creality OS (K1 / KE) update image"
    else:
        ok, why = check_firmware_bin(fw)
    if not ok: raise Stop(f"Not put on the card: {why}.")
    note(why)
    if not c or not (c.mount and os.path.isdir(c.mount)): raise Stop("Plug in and open the printer's card (or USB stick for K1), then run this again.")
    if not c.is_fat() or c.fs == "exfat": raise Stop("The card must be FAT32 first: gadgets printer format --yes-format")
    old = [n for n in os.listdir(c.mount) if n.lower().endswith((".bin", ".img")) and not n.startswith(".")]
    if len(old) == 1 and C.sha256_file(os.path.join(c.mount, old[0])) == h:
        note(f"this firmware is already on the card as {old[0]}, and it is the only one: nothing to do")
        tip("If the printer didn't flash it, the board may be skipping that file name: rename it on the card (any new name ending in .bin) and try again.")
        return
    if (C.free_space(c.mount) or 0) < os.path.getsize(fw) + C.MB:
        raise Stop("There isn't enough free space on the card for the firmware file. Nothing was changed.")
    if C.MODE == "scan": note("would put this firmware on the card (scan only: nothing was changed)"); return
    if old and ask(f"Move the {len(old)} older firmware file(s) on the card to the stick's Quarantine first?", auto_ok=True):
        for n in old: s.move(os.path.join(c.mount, n), "old firmware file on printer card")
    ext = os.path.splitext(fw)[1].lower()
    name = os.path.basename(fw) if ext == ".img" else "FW" + time.strftime("%d%H%M") + ".bin"
    dst = os.path.join(c.mount, name)
    s.created(dst)
    import shutil
    try:
        shutil.copyfile(fw, dst)
    except OSError:
        raise Stop("The firmware could not be copied to the card (is its lock switch on, or is it failing?). "
                   f"Anything already changed can be put back with: {C.UNDO_CMD} undo")
    try: os.sync()
    except AttributeError: pass
    if C.sha256_file(dst) != h: raise Stop("The copy on the card doesn't match the download: the card may be failing. Try another card.")
    fixed(f"firmware copied to the card as {name} and verified")
    tip("Now: eject the card, printer OFF, insert the card, power ON and wait (screen may stay blank 1-2 minutes). "
        "Afterwards check the version in the printer's 'About' / 'Info' menu.")


def printer_format(c, s, args):
    import shutil
    if not c or not c.dev and not (C.OS == "windows" and c.mount): raise Stop("Choose the printer card with --device.")
    if C.MODE == "scan": note("would format the card (scan only: nothing was changed)"); return
    if "--yes-format" not in C.FLAGS: raise Stop("Formatting erases the card's layout. Add --yes-format to go ahead (files are copied off and back).")
    if c.size and c.size > 34 * 10 ** 9 and C.OS == "windows":
        raise Stop("Windows can't make FAT32 on cards over 32 GB. Use an 8-32 GB card (best for printers anyway).")
    plugged = any((x.dev and x.dev == c.dev) or (C.OS == "windows" and x.mount and c.mount and x.mount[:2].lower() == c.mount[:2].lower())
                  for x in C.find_cards()) or (os.environ.get("UNBRICK_TEST_LOOP") == "1" and C.OS == "mac")   # tests: disk images
    if not plugged or C._is_stick(c.mount):
        raise Stop("That isn't a memory card or USB stick plugged into this computer, so it was not formatted.")
    if c.is_fat() and c.fs != "exfat" and "--yes-format-again" not in C.FLAGS:
        try:
            raw = fatfs.Raw(c.raw_path); v = fatfs.Volume(raw, c.voloff); raw.close()
            if v.kind == "FAT32" and v.csize == 4096:
                note("the card is already FAT32 with 4 KB clusters: nothing to do (add --yes-format-again to format it anyway)")
                return
        except (fatfs.FsError, TypeError):
            pass
    keep = None
    if c.fs and not (c.mount and os.path.isdir(c.mount)):
        raise Stop("The card isn't open on this computer, so its files can't be copied off first. Open it (unplug it and plug it back in), then try again. It was not formatted.")
    if c.mount and os.path.isdir(c.mount):
        total = sum(os.path.getsize(os.path.join(r, n)) for r, _, fs in os.walk(c.mount) for n in fs
                    if os.path.isfile(os.path.join(r, n)))
        base = s.dir if total < 500 * C.MB else os.path.join(C.user_home(), "Unbrick-Recovered")
        keep = os.path.join(base, "printer-card-files-" + time.strftime("%Y%m%d-%H%M%S"))
        if (C.free_space(os.path.dirname(base) if not os.path.isdir(base) else base) or 0) < total + 50 * C.MB:
            raise Stop(f"There isn't room to keep a copy of the card's {hsize(total)} of files first, so it was not formatted.")
        note(f"copying the card's {hsize(total)} of files off first")
        try:
            shutil.copytree(c.mount, keep, ignore=shutil.ignore_patterns(".Spotlight-V100", ".fseventsd", ".Trashes"))
        except (OSError, shutil.Error):
            raise Stop("Some of the card's files could not be read, so it was not formatted. Copy what you need off it first "
                       f"(what was copied so far is in {keep}).")
        C.chown_like_user(keep)
    say(f"  ERASING the {c.name()} now...")
    state = None
    if C.OS == "linux":
        state = C.Mount.release(c.dev)
        rc, _, _ = C.run([C.which("mkfs.fat", "mkfs.vfat") or "mkfs.fat", "-F", "32", "-s", "8", "-S", "512", "-n", "PRINTER", c.dev])
    elif C.OS == "mac":
        C.Mount.release(c.dev)
        rc, _, _ = C.run(["newfs_msdos", "-F", "32", "-c", "8", "-v", "PRINTER", c.raw_path])
        state = ("mac", c.dev)
    else:
        rc, _, _ = C.run(["cmd", "/c", f"format {c.mount[:2]} /FS:FAT32 /A:4096 /Q /V:PRINTER /Y"])
    C.Mount.restore(state)
    if C.OS == "linux" and not state:
        pass
    if rc != 0: raise Stop("The card could not be formatted (its lock switch may be on, or it is too small for FAT32). "
                           + (f"If files are missing from it now, a copy of them is safe in {keep}" if keep else ""))
    # formatting can't be undone; the record says so, and where the copy of the card's files is
    s.announced = True
    s.add({"t": "note", "format": True, "what": "printer card formatted (FAT32, 4 KB clusters)", "where": keep or "-"})
    say("UNDO: formatting can't be undone" + (f"; a copy of the card's files is kept in {keep}" if keep else ""))
    fixed("the card is now FAT32 with 4 KB clusters")
    mp = c.mount if C.OS == "windows" else C.Mount.where(c.dev)      # where it is open NOW: the new name can move it, and an empty folder may be left behind
    if keep and not (mp and os.path.isdir(mp)): warn(f"the card didn't open again, so its files were not copied back. They are safe in {keep}")
    if keep and mp and os.path.isdir(mp):
        for r, ds, fs in os.walk(keep):
            for n in fs:
                src = os.path.join(r, n); dst = os.path.join(mp, os.path.relpath(src, keep))
                os.makedirs(os.path.dirname(dst), exist_ok=True); shutil.copyfile(src, dst)
        fixed("the card's files were copied back")


# ------------------------------------------------------------------ Klipper printers

def klipper_step(roots, s):
    cfgs = klipper.find_configs(roots)
    if not cfgs:
        note("no Klipper printer.cfg found (use --root to point at the printer's system card or its config folder)"); return
    for cfg in cfgs:
        short = "/".join(cfg.replace("\\", "/").split("/")[-3:])
        ok, problems, _ = klipper.validate(cfg)
        cands = klipper.candidates(cfg)
        if ok:
            note(f"{short}: OK ({len(cands)} backup(s) Klipper kept)"); continue
        if problems and _ is not None:
            warn(f"{short}: {'; '.join(problems)}"); continue
        found(f"{short} is broken: {problems[0]}")
        good = None
        for label, path, text, _k in cands:
            if path:
                v, why, _p = klipper.validate(path)
                if v: good = (label, path, None); break
            else:
                import tempfile
                tmp = os.path.join(s.dir if s else tempfile.mkdtemp(prefix="unbrick-klipper-"), "klippy-log-config.cfg")
                with open(tmp, "w", encoding="utf-8") as f: f.write(text)
                v, why, _p = klipper.validate(tmp)
                if v: good = (label, tmp, " (all included files are merged into it)"); break
        if not good:
            warn("no good backup of printer.cfg was found; restore your own copy or start from the example for your printer on " + OFFICIAL["klipper"])
            continue
        note(f"last good copy: {good[0]}{good[2] or ''}")
        if ask("Put the last good printer.cfg back? (the broken one is kept for undo)", auto_ok=True):
            with open(good[1], "rb") as f: data = f.read()
            try:
                if os.path.exists(cfg): s.replace(cfg, data)
                else:
                    s.created(cfg)
                    with open(cfg, "wb") as f: f.write(data)
            except OSError:
                warn(f"{short} could not be written (is the card read-only?); nothing was changed"); continue
            v, why, _p = klipper.validate(cfg)
            if v: fixed(f"{short} put back from {good[0]} and checked; restart Klipper (FIRMWARE_RESTART) or the printer")
            else: warn(f"{short} still doesn't check out: {why[0] if why else ''}")


def klipper_roots(args, cards):
    if args.get("root"): return [args["root"]]
    roots = [c.mount for c in cards if c.kind == "klipper" and c.mount]
    if roots: return roots
    home = C.user_home()
    roots = [home, "/usr/data"] + (["/home/" + n for n in os.listdir("/home")] if os.path.isdir("/home") else [])
    return roots


# ------------------------------------------------------------------ Steam Deck

def deck_step(c, s, args):
    if c and c.is_ext():
        note("Steam Deck cards use the Linux ext4 format; Windows and Mac can't open them (that's normal)")
    tip("If the Deck says the card isn't detected: switch off, reseat the card, try another card. A card that fails the "
        "check above is wearing out: copy what you need and replace it. Settings > Storage > Format ERASES the card.")
    deck_tips()


def deck_tips():
    tip("SteamOS recovery: download the recovery image from " + OFFICIAL["steamos"] + ", write it to a USB stick (8 GB+) "
        "with Rufus, balenaEtcher or dd, then hold Volume Down and press Power to open the Boot Manager and pick the USB stick. "
        "'Reinstall SteamOS' keeps your games and data; 'Re-image Steam Deck' erases everything (last resort).")


def deck_image(path):
    import bz2, hashlib, struct
    if not path or not os.path.isfile(path): raise Stop("Give the recovery image file you downloaded: gadgets deck image <file>")
    n = os.path.basename(path).lower()
    if not ("steamdeck" in n or "steamos" in n): warn("the file name isn't Valve's (steamdeck-repair-....img.bz2); check where it came from")
    h = hashlib.sha256(); head = b""
    try:
        with open(path, "rb") as f:
            if path.lower().endswith(".bz2"):
                d = bz2.BZ2Decompressor()
                for blk in iter(lambda: f.read(C.MB), b""):
                    h.update(blk)
                    if not d.eof:
                        out = d.decompress(blk)
                        if len(head) < 1024: head += out[:1024]
                if not d.eof: raise Stop("The download is incomplete (the compressed image ends early). Download it again.")
            else:
                for blk in iter(lambda: f.read(C.MB), b""):
                    h.update(blk)
                    if len(head) < 1024: head += blk[:1024]
    except (OSError, EOFError, ValueError):
        raise Stop("The image is damaged (its built-in check failed). Download it again from Valve.")
    if not (head[510:512] == b"\x55\xaa" and head[512:520] == b"EFI PART"):
        raise Stop("This file doesn't contain a disk image (no partition table). Download it again from Valve.")
    note(f"OK: the SteamOS recovery image is complete and intact (SHA-256 {h.hexdigest()})")
    deck_tips()


# ------------------------------------------------------------------ run

def handle(c, s, args, only=None):
    describe(c)
    chosen = bool(args.get("device") or args.get("root") or args.get("image"))
    if c.kind == "unknown" and not chosen and only in (None, "card"):
        note("not from a gadget Unbrick knows, so it is left alone (choose it with --device to check it anyway)")
        return
    if only != "fs-skip":
        fs_step(c, s, args)
    k = c.kind if only in (None, "card") else only
    if only == "card": return
    if k == "switch": switch_step(c, s, args)
    elif k in ("gopro", "dji", "dashcam", "camera"): camera_step(c, s, args)
    elif k == "printer": printer_step(c, s, args)
    elif k == "klipper":
        if c.mount: klipper_step([c.mount], s)
        else: note("open (mount) the printer's system card, then run: gadgets klipper --root <its folder>")
    elif k == "steamdeck": deck_step(c, s, args)


def parse(argv):
    args, pos = {}, []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a.startswith("--yes-"): C.FLAGS.add(a)
        elif a in ("--root", "--device", "--image", "--to", "--sha256", "--backup-cap", "--kind"):
            if i + 1 >= len(argv): raise Stop(f"{a} needs a value.")
            args[a[2:].replace("-", "_")] = argv[i + 1]; i += 1
        elif a in ("-h", "--help", "help"): pos.insert(0, "help")
        else: pos.append(a)
        i += 1
    return pos, args


def main(argv):
    pos, args = parse(argv)
    cmd = pos[0] if pos else "scan"
    if cmd == "help": say(__doc__); return 0
    if cmd == "runs":
        for r in C.sessions()[-20:]: say(f"  {r}")
        return 0
    if cmd == "undo":
        return C.undo(pos[1] if len(pos) > 1 else None, args.get("device"))
    if cmd == "hw":
        here = os.path.dirname(os.path.abspath(__file__))
        if C.OS == "windows":
            return C.subprocess.call(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(here, "hwfix.ps1")] + pos[1:])
        return C.subprocess.call(["bash", os.path.join(here, "hwfix.sh")] + pos[1:])
    if cmd == "deck" and len(pos) > 1 and pos[1] == "image":
        deck_image(pos[2] if len(pos) > 2 else None); return 0
    step({"scan": "Memory cards from gadgets (consoles, cameras, printers, Steam Deck)", "detect": "Memory cards plugged in"}
         .get(cmd, f"Gadgets: {cmd}"))
    if cmd == "klipper":
        cards = [] if args.get("root") else detect_all(args)
        try: s = C.Session()
        except Stop:
            if C.MODE != "scan": raise
            s = None
        klipper_step(klipper_roots(args, cards), s)
        if s and not s.data["actions"]: _forget(s)
        return 0
    cards = detect_all(args)
    if cmd == "printer" and len(pos) > 1:
        c = next((x for x in cards if x.kind == "printer"), cards[0] if len(cards) == 1 else None)
        if pos[1] not in ("firmware", "format"): raise Stop("Use: gadgets printer firmware <file>   or   gadgets printer format --yes-format")
        s = C.Session()
        try:
            if pos[1] == "firmware": printer_firmware(c, s, pos[2] if len(pos) > 2 else None, args.get("sha256"))
            else: printer_format(c, s, args)
        finally:
            if not s.data["actions"] and not os.path.isdir(os.path.join(s.dir, "files")) and \
               not any(n.startswith("printer-card-files") for n in os.listdir(s.dir)):
                _forget(s)
        return 0
    if not cards:
        note("no memory card or USB stick is plugged in (the Unbrick stick doesn't count)")
        if cmd == "deck": deck_tips()
        if cmd == "printer": printer_tips()
        say("\nNext: put the card in this computer's card slot or a USB card reader, wait until it opens, then try again."); return 0
    if cmd == "detect":
        for c in cards: describe(c)
        return 0
    want = {"switch": ("switch",), "camera": ("gopro", "dji", "dashcam", "camera"), "printer": ("printer",),
            "deck": ("steamdeck",)}.get(cmd)
    if want and not (args.get("device") or args.get("root") or args.get("image")):
        cards = [c for c in cards if c.kind in want]
        if not cards:
            note(f"no {cmd} card found among the cards plugged in; choose one with --device or --root")
            if cmd == "deck": deck_tips()
            if cmd == "printer": printer_tips()
            return 0
    try:
        s = C.Session()
    except Stop:
        if C.MODE != "scan": raise
        s = None                      # looking only: nothing will be written, so no undo record is needed
    if cmd not in ("scan", "card", "switch", "camera", "printer", "deck"):
        raise Stop(f"Unknown command '{clean(cmd)}'. Try: gadgets help")
    for c in cards:
        try:
            if cmd in ("scan", "card"): handle(c, s, args, "card" if cmd == "card" else None)
            elif cmd == "switch": handle(c, s, args, "switch")
            elif cmd == "camera": handle(c, s, args, c.kind if c.kind in ("gopro", "dji", "dashcam") else "camera")
            elif cmd == "printer": handle(c, s, args, "printer")
            elif cmd == "deck": handle(c, s, args, "steamdeck")
        except Stop as e:
            warn(f"{c.name()}: {e}")
        except KeyboardInterrupt:
            raise
        except Exception:
            if os.environ.get("UNBRICK_DEBUG") == "1": raise
            warn(f"{c.name()}: the check stopped unexpectedly; nothing more was changed on it"
                 + (f" (anything already changed can be put back with: {C.UNDO_CMD} undo)" if s and s.data["actions"] else ""))
    if s and not s.data["actions"]:
        _forget(s)
    elif s and os.path.realpath(s.dir).startswith(os.path.realpath(C.user_home()) + os.sep): C.chown_like_user(s.dir)
    closing(cards, cmd == "scan" and not (args.get("device") or args.get("root") or args.get("image")))
    return 0


def closing(cards, looked_around):
    """One last line: what was found, and the single best next step."""
    t = C.TALLY; left = t["found"] + t["warn"]; n = len(left)
    if looked_around and all(c.kind == "unknown" for c in cards) and not left and not t["fixed"]:
        say("\nResult: a card is plugged in, but it isn't from a gadget Unbrick knows, so nothing on it was checked."); return
    many = lambda k: f"{k} thing" + ("" if k == 1 else "s")
    if HAND_ON: say(f'\nResult: damaged videos were found and copied to this computer. The originals are still on the card.\nNext: open "Repair broken files" in Unbrick and choose this folder: {HAND_ON}'); return
    if t["found"] and C.MODE == "scan": say(f"\nResult: {many(n)} found. Press Fix: it puts right what is safe to change, and everything it changes can be undone."); return
    if C.MODE == "auto" and t["fixed"]:
        more = len(t["found"]) - len(t["fixed"])
        say(f"\nResult: {many(len(t['fixed']))} put right. " + (f"Still to look at: {t['warn'][0]}" if t["warn"] else f"{many(more)} more needs you: read the FOUND lines above." if more > 0 else
            "Eject the card properly and try it in the gadget. Undo can put everything back.")); return
    if n: say(f"\nResult: {many(n)} still need{'s' if n == 1 else ''} you. Start with: {left[0]}"); return
    say("\nResult: " + (f"nothing wrong seen, but {t['unchecked'][0]}, so this isn't an all-clear." if t["unchecked"] else
                      "nothing wrong found on the card. If the gadget still complains, clean the card's contacts and try another card in it."))


def _forget(s):
    """A run that changed nothing leaves no empty undo record behind."""
    import shutil
    try: shutil.rmtree(s.dir)
    except OSError: pass


def _stop_signal(signum, frame):
    """Closing the window or a stop button sends TERM/HUP: stop like Ctrl+C, so the card is opened again and the
    undo record is complete."""
    raise KeyboardInterrupt


if __name__ == "__main__":
    import signal
    for _sig in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, _sig):
            try: signal.signal(getattr(signal, _sig), _stop_signal)
            except (OSError, ValueError): pass
    try:
        sys.exit(main(sys.argv[1:]))
    except Stop as e:
        say(f"  {e}"); sys.exit(1)
    except KeyboardInterrupt:
        say(f"  Stopped. Anything already changed can be put back with: {C.UNDO_CMD} undo"); sys.exit(130)
    except Exception:
        if os.environ.get("UNBRICK_DEBUG") == "1": raise
        say("  Something unexpected went wrong in the gadgets check, so it stopped. Nothing more was changed; "
            f"anything already changed can be put back with: {C.UNDO_CMD} undo"); sys.exit(1)
