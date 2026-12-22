#!/usr/bin/env python3
"""Unbrick Secure Boot 2026 check. Microsoft's 2011 Secure Boot certificates expire in 2026 and are being replaced by
2023 ones. A PC whose firmware never got the 2023 certificates will gradually stop accepting new boot loaders (Windows
updates, Linux shims, rescue sticks); a PC that got them but still boots an old loader can be refused after updates.

  python3 secureboot2026.py          check: is Secure Boot on, which certificates the firmware trusts, what boots
  MODE=auto python3 secureboot2026.py   Windows: start Microsoft's own certificate update; Linux: fwupd firmware updates
Never switches Secure Boot off, never edits firmware variables directly: only Microsoft's/the vendor's own update paths.
"""
import os, platform, re, shutil, subprocess, sys, time

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
def say(s=""): print(s, flush=True)
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}")
def run(c, t=120):
    try: return subprocess.run(c, capture_output=True, text=True, timeout=t, errors="replace")
    except Exception: return subprocess.CompletedProcess(c, 1, "", "")
def ps(s): return run(["powershell", "-NoProfile", "-Command", s]).stdout.strip()

NEW = ("Windows UEFI CA 2023", "Microsoft UEFI CA 2023", "Microsoft Corporation KEK 2K CA 2023", "Microsoft Option ROM UEFI CA 2023")

def gate(volumes):
    """The stick's own encryption check (encryption.py) before any firmware change: BitLocker or a security chip may ask for
    a recovery key afterwards. True only if it's safe or the person said they have the key."""
    tty = bool(sys.stdin and sys.stdin.isatty())
    for v in volumes:
        try:
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import encryption
            ask = lambda sure=False: encryption.encryption_gate(v, "firmware", mode="ask" if tty else "auto", confirmed=sure)
            g = ask()
            if g.verdict == encryption.SKIP and OS == "Windows" and g.scheme == "bitlocker" and tty:   # PowerShell runs hidden there, so ask here
                say(f"  {g.reason}")
                if input("  Do you have this PC's BitLocker recovery key saved somewhere else (paper, phone, aka.ms/myrecoverykey)? [y/N] ").strip().lower().startswith("y"): g = ask(True)
        except Exception: say(f"  WARNING: Unbrick couldn't check whether {v} is encrypted, so the firmware wasn't changed."); return False
        for n in g.notes: say(f"  {n}")
        if g.verdict == encryption.SKIP:
            say(f"  WARNING: {g.reason}")
            say("  The firmware wasn't changed. Once you have the recovery key, run secureboot2026.py with MODE=auto in a terminal, where it can ask you."); return False
    return True

def linux_disks():
    out = []
    for l in run(["lsblk", "-d", "-n", "-b", "-p", "-o", "NAME,TYPE,RM,SIZE,TRAN"]).stdout.splitlines():
        p = l.split() + [""]
        if len(p) > 4 and p[1] == "disk" and p[2] == "0" and p[3] != "0" and p[4] != "usb": out.append(p[0])
    return out or ["/"]

def windows():
    say("[1/3] Secure Boot"); say("  (How it works: the firmware only starts boot loaders signed by certificates it trusts.)")
    on = ps("try { Confirm-SecureBootUEFI } catch [PlatformNotSupportedException] { 'unsupported' } catch { 'unknown' }")
    if on not in ("True", "False", "unsupported"): say("  Couldn't check: Windows only answers this for an administrator. Start Unbrick as administrator and try again."); return 2
    say(f"  Secure Boot: {'on' if on == 'True' else 'off' if on == 'False' else 'not supported (old BIOS mode)'}")
    if on != "True": say("  Nothing to update while Secure Boot is off. (Windows 11 expects it on: turn it on in the firmware settings when convenient.)"); return 0
    say("[2/3] Certificates the firmware trusts")
    db = ps("[Text.Encoding]::ASCII.GetString((Get-SecureBootUEFI db).bytes)"); kek = ps("[Text.Encoding]::ASCII.GetString((Get-SecureBootUEFI KEK).bytes)")
    if "Microsoft" not in db or "Microsoft" not in kek: say("  Couldn't read the certificate lists, so this can't be told. Check for a BIOS/UEFI update from the PC maker."); return 2
    have = {n: (n in db or n in kek) for n in NEW}
    third = "Microsoft Corporation UEFI CA 2011" in db   # PCs that never trusted the third-party certificate don't get its 2023 one either
    needed = [n for n in NEW[:3] if third or n != "Microsoft UEFI CA 2023"]
    for n, h in have.items(): say(f"  {'ok' if h else 'MISSING' if n in needed else 'not needed'}: {n}")
    say("[3/3] Update")
    if all(have[n] for n in needed): say("  This PC already trusts the 2023 certificates: it's ready for 2026."); return 0
    say("  WARNING: this PC still relies only on the 2011 certificates that expire in 2026.")
    say("  (How it works: Microsoft's own Secure Boot update task adds the 2023 certificates; a firmware (BIOS) update from the PC maker can also do it.)")
    if MODE != "auto": say("  Fix starts Microsoft's update (needs two restarts). Also check the PC maker's site for a BIOS update."); return 1
    if not gate([os.environ.get("SystemDrive") or "C:"]): return 1
    say("  Before restarting: if this PC uses BitLocker, have its recovery key ready (aka.ms/myrecoverykey). Some PCs ask for it once.")
    ok = ps("$ErrorActionPreference='Stop'; Set-ItemProperty 'HKLM:\\SYSTEM\\CurrentControlSet\\Control\\Secureboot' -Name AvailableUpdates -Value 0x5944 -Type DWord; "
       "Start-ScheduledTask -TaskName '\\Microsoft\\Windows\\PI\\Secure-Boot-Update'; 'started'")
    if not ok.endswith("started"): say("  WARNING: Microsoft's update couldn't be started (it needs an administrator and an up-to-date Windows). Run Windows Update, then try again."); return 1
    say("  Microsoft's Secure Boot certificate update has started. Restart twice, then run this check again to see if it worked.")
    say("  If the update reports the firmware refused it, install the PC maker's latest BIOS/UEFI update first."); return 0

def linux():
    say("[1/3] Secure Boot")
    if not shutil.which("mokutil"): say("  mokutil isn't installed (sudo apt install mokutil): it reads the firmware's Secure Boot state."); return 1
    m = run(["mokutil", "--sb-state"]); st = (m.stdout + m.stderr).strip(); say(f"  {st or 'unknown'}")
    if "not supported" in st.lower() or "doesn't support" in st.lower(): say("  This computer starts the older (BIOS) way, so this doesn't affect it."); return 0
    if "secureboot" not in st.lower(): say("  Couldn't read the firmware's Secure Boot state, so this wasn't checked. Try again with sudo."); return 2
    if "enabled" not in st.lower(): say("  Secure Boot is off: older loaders keep working; nothing to update."); return 0
    say("[2/3] Certificates the firmware trusts")
    db = run(["mokutil", "--db"]).stdout + run(["mokutil", "--kek"]).stdout
    if "Microsoft" not in db: say("  Couldn't read the certificate lists (or this PC trusts none of Microsoft's), so this can't be told."); return 2
    have = {n: n in db for n in NEW}
    for n, h in have.items(): say(f"  {'ok' if h else 'MISSING'}: {n}")
    say("[3/3] Update")
    if have["Microsoft UEFI CA 2023"]: say("  This PC trusts the 2023 certificate Linux shims are moving to."); return 0
    say("  WARNING: only the 2011 certificates: future Linux shims signed with the 2023 key won't start here until the firmware is updated.")
    if not shutil.which("fwupdmgr"): say("  Install fwupd (sudo apt install fwupd), or get a BIOS/UEFI update from the PC maker."); return 1
    if MODE != "auto": say("  Fix asks fwupd (the official Linux firmware update service) for KEK/db and firmware updates."); return 1
    if not gate(linux_disks()): return 1
    run(["fwupdmgr", "refresh", "--force"], 300); r = run(["fwupdmgr", "update", "-y", "--no-reboot-check"], 1800)
    say((r.stdout or "").strip()[-600:] or "  fwupd finished.")
    if r.returncode == 2: say("  The PC maker offers no update through fwupd. Look for a BIOS/UEFI update on its support page."); return 1
    if r.returncode: say("  WARNING: the firmware updates didn't finish. Nothing is confirmed as installed; try again, or use the PC maker's own update."); return 1
    fixed("firmware/Secure Boot updates offered by the PC maker through fwupd were applied (restart to finish)."); return 0

def main():
    if OS == "Windows": return windows()
    if OS == "Linux": return linux()
    say("  Macs don't use Microsoft's Secure Boot certificates (Apple has its own start-up security), so nothing to do here."); return 0

if __name__ == "__main__":
    try: sys.exit(main())
    except Exception: say("  The Secure Boot check hit something unexpected and stopped."); sys.exit(2)
