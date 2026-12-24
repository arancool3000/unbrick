#!/usr/bin/env python3
"""Unbrick Secure Boot 2026 check. Microsoft's 2011 Secure Boot certificates ran out in 2026 (June and October) and are
replaced by 2023 ones. A PC whose firmware never got the 2023 certificates keeps starting as before, but gets no new
Secure Boot protection, and start-up files signed only with the new certificates (later Linux and rescue sticks) won't start.

  python3 secureboot2026.py          check: is Secure Boot on, which certificates the firmware trusts, what boots
  MODE=auto python3 secureboot2026.py   Windows: start Microsoft's own certificate update; Linux: fwupd firmware updates
Never switches Secure Boot off, never edits firmware variables directly: only Microsoft's/the vendor's own update paths.
Exit codes: 0 nothing to do, or the update was started; 1 something needs you; 2 couldn't check.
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

RESTARTS = 2   # Microsoft's update needs two, and each can change what BitLocker's security chip measures
CIM = ("$ErrorActionPreference='Stop'; $q=@{Namespace='root\\cimv2\\Security\\MicrosoftVolumeEncryption'; ClassName='Win32_EncryptableVolume'; Filter=\"DriveLetter='DRIVE'\"}; "
       "function Ask-Volume($m, $a) { $v=Get-CimInstance @q; if ($a) { Invoke-CimMethod -InputObject $v -MethodName $m -Arguments $a } else { Invoke-CimMethod -InputObject $v -MethodName $m } }; ")
def bitlocker(drive, script):
    drive = drive.rstrip("\\/")[:2]
    return ps((CIM + script).replace("DRIVE", drive)) if re.fullmatch(r"[A-Za-z]:", drive) else ""
def pause_bitlocker(drive):
    """The gate has made sure the recovery key is saved, and paused BitLocker for one restart. This update needs two: make it so
    and read the count back. False if that couldn't be confirmed; BitLocker is then switched straight back on, as it was before."""
    return bitlocker(drive, "try { "
        "[void](Ask-Volume EnableKeyProtectors); "   # on, then off again: pausing a disk that is already paused may keep the old count
        f"$r=Ask-Volume DisableKeyProtectors @{{DisableCount=[uint32]{RESTARTS}}}; $n=(Ask-Volume GetSuspendCount).SuspendCount; "
        f"if ($r.ReturnValue -eq 0 -and $n -eq {RESTARTS}) {{ 'paused' }} else {{ throw 'not two' }} }} "
        "catch { manage-bde -protectors -enable DRIVE | Out-Null; 'no' }").endswith("paused")
def restarts_left(drive): return bitlocker(drive, "try { (Ask-Volume GetSuspendCount).SuspendCount } catch { 'unknown' }")
def resume_bitlocker(drive): bitlocker(drive, "manage-bde -protectors -enable DRIVE | Out-Null")

def gate(volumes):
    """The stick's own encryption check (encryption.py) before any firmware change: BitLocker or a security chip may ask for
    a recovery key afterwards. True (or 'paused', when BitLocker was paused for it) only if it's safe or the person said they
    have the key."""
    go = True; tty = bool(sys.stdin and sys.stdin.isatty())
    for v in volumes:
        try:
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import encryption
            ask = lambda sure=False: encryption.encryption_gate(v, "firmware", mode="ask" if tty else "auto", confirmed=sure)
            g = ask()
            if g.verdict == encryption.SKIP and OS == "Windows" and g.scheme == "bitlocker" and tty:   # PowerShell runs hidden there, so ask here
                say(f"  {g.reason}")
                if input("  Do you have this PC's BitLocker recovery key saved somewhere else (paper, phone, aka.ms/myrecoverykey)? [y/N] ").strip().lower().startswith("y"): g = ask(True)
        except Exception: say(f"  WARNING: Unbrick couldn't check whether {v} is encrypted, so the firmware wasn't changed."); return False
        for n in g.notes:
            if "one restart" not in n: say(f"  {n}")   # this update needs two: said below, once that is really set
        if g.verdict == encryption.SKIP:
            say(f"  WARNING: {g.reason}")
            say("  The firmware wasn't changed.")
            me = f'"{sys.executable}" "{os.path.abspath(__file__)}"'
            if OS != "Windows": say(f"Next step: find the recovery key or passphrase, then type this in a terminal, where it can ask you about it:  sudo MODE=auto {me}")
            elif os.path.basename(sys.executable).lower().startswith("python"):
                say(f"Next step: find the recovery key, then open Command Prompt as administrator, where this can ask you about it, and type:  set MODE=auto& {me}")
            else: say("Next step: let Windows Update do it. It brings the same certificates and looks after BitLocker itself. Keep the recovery key to hand all the same (aka.ms/myrecoverykey).")
            return False
        if OS == "Windows" and g.scheme == "bitlocker" and any("already paused" in n for n in g.notes):
            if restarts_left(v) == "1":   # it would come back on between the two restarts
                say("  WARNING: BitLocker is paused for one more restart only, and this update needs two, so it wasn't started.")
                say("Next step: restart once, then press Fix again."); return False
        elif OS == "Windows" and g.scheme == "bitlocker":
            if not pause_bitlocker(v):
                say("  WARNING: BitLocker couldn't be paused for both restarts, so the update wasn't started (Windows could have asked for the recovery key).")
                say("Next step: let Windows Update do it. It brings the same certificates and handles BitLocker itself."); return False
            say(f"  BitLocker is paused for the next {RESTARTS} restarts, so it shouldn't ask for the recovery key. It switches itself back on after the second."); go = "paused"
    return go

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
    both = ps("[Text.Encoding]::ASCII.GetString((Get-SecureBootUEFI db).bytes); '=====KEK====='; [Text.Encoding]::ASCII.GetString((Get-SecureBootUEFI KEK).bytes)").split("=====KEK=====")
    db, kek = both[0], both[-1]
    if "Microsoft" not in db or "Microsoft" not in kek: say("  Couldn't read the certificate lists, so this can't be told. Check for a BIOS/UEFI update from the PC maker."); return 2
    have = {n: (n in db or n in kek) for n in NEW}
    third = "Microsoft Corporation UEFI CA 2011" in db   # PCs that never trusted the third-party certificate don't get its 2023 one either
    needed = [n for n in NEW[:3] if third or n != "Microsoft UEFI CA 2023"]
    for n, h in have.items(): say(f"  {'ok' if h else 'MISSING' if n in needed else 'not needed'}: {n}")
    say("[3/3] Update")
    if all(have[n] for n in needed): say("  This PC already trusts the 2023 certificates. Nothing to do."); return 0
    say("  WARNING: this PC doesn't have all of the 2023 certificates; the 2011 ones ran out in 2026. It still starts as before, but misses new start-up protection.")
    say("  (How it works: Microsoft's own Secure Boot update task adds the 2023 certificates; a firmware (BIOS) update from the PC maker can also do it.)")
    if MODE != "auto": say("Next step: have your BitLocker recovery key to hand (aka.ms/myrecoverykey), then press Fix. It starts Microsoft's own update, which needs two restarts."); return 1
    drive = os.environ.get("SystemDrive") or "C:"; go = gate([drive])
    if not go: return 1
    say("  Before restarting: if this PC uses BitLocker, have its recovery key ready all the same (aka.ms/myrecoverykey). Some PCs ask for it once.")
    ok = ps("$ErrorActionPreference='Stop'; Set-ItemProperty 'HKLM:\\SYSTEM\\CurrentControlSet\\Control\\Secureboot' -Name AvailableUpdates -Value 0x5944 -Type DWord; "
       "Start-ScheduledTask -TaskName '\\Microsoft\\Windows\\PI\\Secure-Boot-Update'; 'started'")
    if not ok.endswith("started"):
        if go == "paused": resume_bitlocker(drive)   # nothing will change after all, so don't leave it paused
        say("  WARNING: Microsoft's update couldn't be started (it needs an administrator and an up-to-date Windows). Run Windows Update, then try again."); return 1
    say("  Microsoft's Secure Boot certificate update has started.")
    say("Next step: restart, leave the PC on for about 15 minutes so Windows can do the second part, then restart again and run this check. If certificates are still missing then, install the PC maker's latest BIOS update and press Fix once more."); return 0

def linux():
    say("[1/3] Secure Boot")
    if not shutil.which("mokutil"):
        if not os.path.isdir("/sys/firmware/efi"): say("  This computer starts the older (BIOS) way or has no UEFI, so this doesn't affect it."); return 0
        say("  Couldn't check: the small program that reads this (mokutil) isn't installed.")
        say("Next step: install the package mokutil with this computer's software installer, then check again."); return 2
    m = run(["mokutil", "--sb-state"]); st = (m.stdout + m.stderr).strip(); say(f"  {st or 'unknown'}")
    if "not supported" in st.lower() or "doesn't support" in st.lower(): say("  This computer starts the older (BIOS) way, so this doesn't affect it."); return 0
    if "secureboot" not in st.lower(): say("  Couldn't read the firmware's Secure Boot state, so this wasn't checked. Try again with sudo."); return 2
    if "enabled" not in st.lower(): say("  Secure Boot is off: older loaders keep working; nothing to update."); return 0
    say("[2/3] Certificates the firmware trusts")
    db = run(["mokutil", "--db"]).stdout + run(["mokutil", "--kek"]).stdout
    if "Microsoft" not in db: say("  Couldn't read the certificate lists (or this PC trusts none of Microsoft's), so this can't be told."); return 2
    have = {n: n in db for n in NEW}
    for n, h in have.items(): say(f"  {'ok' if h else 'MISSING' if n == 'Microsoft UEFI CA 2023' else 'not needed for Linux'}: {n}")
    say("[3/3] Update")
    if have["Microsoft UEFI CA 2023"]: say("  This PC already trusts the 2023 certificate Linux needs. Nothing to do."); return 0
    say("  WARNING: only the 2011 certificates. It starts as before, but later Linux versions signed only with the 2023 one won't start here until the firmware is updated.")
    if not shutil.which("fwupdmgr"): say("Next step: install the package fwupd with this computer's software installer and press Fix, or get a BIOS update from the PC maker."); return 1
    if MODE != "auto": say("Next step: plug in the charger and press Fix. It asks fwupd, Linux's official firmware update service, for the PC maker's updates."); return 1
    if not gate(linux_disks()): return 1
    say("  Asking fwupd for the PC maker's updates. This can take several minutes. Keep it plugged in...")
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
