#!/usr/bin/env python3
"""Unbrick tiny rescue system: is it on this stick, complete, and in the start menu? Mac, Linux, Windows.

The tiny rescue system (rescue-tiny/ in the source) is what a computer that no longer starts can start from.
This checks it link by link, like the network doctor, and stops at the first broken link:
  1 files     are the three files for this kind of computer on the stick (kernel, first stage, tools)?
  2 intact    does each file start the way its kind of file must (a damaged copy usually does not)?
  3 size      do they fit the plan (under 150 MB), and does the stick have room for reports?
  4 menu      does the stick's start menu (EFI/debian/grub.cfg) offer the tiny system?
MODE=scan explains only; MODE=auto also adds the tiny system to the stick's start menu (after saving a copy
of the menu: "tinyos.py undo" puts it back). It never touches this computer's own disks.
"""
import os, sys, platform, shutil, time

MODE = (os.environ.get("MODE") or "scan").lower()
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# in the beginner layout everything is in "System files", but what a computer starts from stays at the top of the stick
TOP = os.path.dirname(STICK) if os.path.basename(STICK).lower() == "system files" else STICK
TINY = os.path.join(TOP, "unbrick", "tiny")
GRUB = os.path.join(TOP, "EFI", "debian", "grub.cfg")
BACKUP = GRUB + ".unbrick-tiny-backup"
LOG = os.path.join(STICK, "Reports", "tinyos.log")
MARK = "# unbrick-tiny: start entries for the tiny rescue system"
BLOCK = MARK + """
search --no-floppy --set=root --file /unbrick/unbrick-stick.txt
if [ "$grub_cpu" = "x86_64" ]; then unbrick_tiny=amd64; else unbrick_tiny=arm64; fi
if [ -f /unbrick/tiny/grub-tiny-$unbrick_tiny.cfg ]; then source /unbrick/tiny/grub-tiny-$unbrick_tiny.cfg; fi
# end unbrick-tiny
"""

def say(s=""): print(s, flush=True)
def log(s):
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a") as f: f.write(time.strftime("%F %T ") + s + "\n")
    except OSError: pass

def arch():
    m = platform.machine().lower()
    return "arm64" if m in ("arm64", "aarch64", "armv8", "arm64e") else "amd64"

def head(p, n=8):
    try:
        with open(p, "rb") as f: return f.read(n)
    except OSError: return b""

def kernel_ok(p, a):
    h = head(p, 0x40 + 4)
    if a == "amd64": return h[:2] == b"MZ"                    # a PC kernel is also a UEFI program: starts with MZ
    return h[:2] == b"MZ" or h[0x38:0x3c] == b"ARM\x64"       # Arm: UEFI-startable, or the plain Arm64 image

def put(data, dst):
    """Write beside, then swap in: a stick pulled out half-way still has a whole start menu."""
    with open(dst + ".new", "wb") as f: f.write(data); f.flush(); os.fsync(f.fileno())
    os.replace(dst + ".new", dst)

def undo():
    if not os.path.exists(BACKUP): say("Nothing to undo: the start menu was not changed by this tool."); return 0
    put(open(BACKUP, "rb").read(), GRUB); os.remove(BACKUP); log("undo: restored grub.cfg")
    say("Done: the stick's start menu is back exactly as it was."); return 0

def main():
    if len(sys.argv) > 1 and sys.argv[1] == "undo": return undo()
    a = arch()
    say(f"Tiny rescue system on the stick, for this kind of computer ({a})")
    say("How it works: a computer that no longer starts can start from the stick instead. Its firmware runs")
    say("the signed start-up program (shim), which runs GRUB, which loads the tiny system's kernel and our own")
    say("first stage; that finds the stick by its marker file and opens the tools with Unbrick's menu.")
    say()
    files = {"kernel": f"vmlinuz-{a}", "first stage": f"initrd-{a}.img", "tools": f"tools-{a}.squashfs"}
    say("1 files: are the three files there?")
    missing = [k for k, f in files.items() if not os.path.isfile(os.path.join(TINY, f))]
    if missing:
        say(f"  NOT YET: missing {', '.join(missing)} in unbrick/tiny. The full Unbrick download for USB sticks")
        say("  includes them; copy all of its files onto the stick again. (Builders: rescue-tiny/build-tiny.sh.)")
        return 0
    say("  OK")
    say("2 intact: does each file look like what it should be?")
    bad = []
    if not kernel_ok(os.path.join(TINY, files["kernel"]), a): bad.append("kernel")
    if head(os.path.join(TINY, files["first stage"]), 2) != b"\x1f\x8b": bad.append("first stage")
    if head(os.path.join(TINY, files["tools"]), 4) != b"hsqs": bad.append("tools")
    if bad:
        say(f"  DAMAGED: {', '.join(bad)}. A copy that stopped half way does this; copy unbrick/tiny onto the stick again.")
        log(f"damaged: {bad}"); return 0
    say("  OK")
    say("3 size: does it fit?")
    mb = sum(os.path.getsize(os.path.join(TINY, f)) for f in files.values()) // 2**20
    free = shutil.disk_usage(STICK).free // 2**20
    say(f"  {mb} MB in all (plan: under 150 MB); {free} MB free on the stick for reports and rescued files.")
    if free < 200: say("  Tip: under 200 MB free; rescued files need room. Delete old things in Recovered/ on the stick.")
    say("4 menu: does the stick's start menu offer it?")
    if not os.path.isfile(GRUB):
        say("  This stick has no start menu (EFI/debian/grub.cfg): it is the app-only download. The rescue")
        say("  download adds the start-up files; with them, this tool can add the tiny system to the menu.")
        return 0
    try: cfg = open(GRUB, encoding="utf-8", errors="replace").read()
    except OSError as e: log(f"read grub.cfg: {e}"); say("  Could not read the start menu (the stick may be read-only)."); return 0
    if MARK in cfg or "/unbrick/tiny/" in cfg:
        say("  OK: the start menu offers \"Unbrick tiny rescue system\"."); return 0
    if MODE != "auto":
        say("  NOT YET: the start menu does not offer it. Press Fix to add it (the menu is saved first; Undo puts it back).")
        return 0
    try:
        old = open(GRUB, "rb").read(); put(old, BACKUP)
        put(old + (("\n" if not cfg.endswith("\n") else "") + BLOCK).encode(), GRUB)
        log("added tiny entries to grub.cfg (backup: grub.cfg.unbrick-tiny-backup)")
    except OSError as e:
        log(f"write grub.cfg: {e}"); say("  Could not change the start menu (the stick may be locked or read-only). Nothing was changed.")
        return 0
    ok = MARK in open(GRUB, encoding="utf-8", errors="replace").read()
    say(f"  {time.strftime('%H:%M:%S')} FIXED: the start menu now offers \"Unbrick tiny rescue system\"." if ok else "  The change did not stick; Undo restores the saved menu.")
    return 0

if __name__ == "__main__":
    try: sys.exit(main())
    except Exception as e:
        log(f"error: {e!r}"); say("Something unexpected stopped the check. Details were saved in Reports/tinyos.log on the stick.")
        sys.exit(1)
