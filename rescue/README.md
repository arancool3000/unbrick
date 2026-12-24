# Unbrick rescue system (drag-and-drop stick)

This is the part of Unbrick that a **broken** computer starts from. It needs no installer and no partitioning:
copy the files onto any FAT32 USB stick (from a phone, Windows or a Mac) and a PC with UEFI firmware can
start from it, **with Secure Boot left on**. On a computer that still works, the same stick opens the
Unbrick app as before.

```
EFI/BOOT/BOOTX64.EFI        Debian's shim, signed by Microsoft (2011 and 2023 UEFI CA, see below)
EFI/BOOT/grubx64.efi        Debian's signed GRUB
EFI/BOOT/mmx64.efi          Debian's signed MOK manager (shim opens it only if something needs approving)
EFI/debian/grub.cfg         the start menu (GRUB's built-in start folder is EFI/debian)
unbrick/unbrick-stick.txt   the marker file: how GRUB and the system find the stick
unbrick/live/               vmlinuz (Debian-signed kernel), initrd.img, filesystem.squashfs
```

A PC's firmware starts `\EFI\BOOT\BOOTX64.EFI` from any FAT32 stick by itself. Shim checks GRUB and the kernel
against Debian's key; GRUB finds the stick by the **marker file** (first the disk it started from, then any disk),
never by its name or serial number, because phones and Windows may rename sticks. Debian's live-boot finds
`unbrick/live/filesystem.squashfs` the same way, by path. Then `unbrick.service` runs `unbrick-start` on the
screen: Unbrick's hands-free repair (`ScanAndFix/offline-repair.sh` on the stick) with its 10-second countdown,
then a menu: repair, check only, Wi-Fi (nmtui), last report, recover deleted files (PhotoRec), command line,
restart, switch off. A network cable connects by itself.

Every file is under 4 GB (FAT32's limit); the biggest, `filesystem.squashfs`, is a few hundred MB.

## Build and test

```bash
sudo rescue/build-rescue.sh amd64 rescue-out     # Debian 13 + mmdebstrap squashfs-tools dpkg-dev, as root
sudo rescue/build-rescue.sh arm64 rescue-out     # optional: Arm PCs (adds EFI/BOOT/BOOTAA64.EFI, unbrick/live-arm64)
bash rescue/test-boot.sh rescue-out              # QEMU + OVMF, Secure Boot on; on a Mac it runs in the Lima VM
```

GitHub Actions (`.github/workflows/app.yml`) builds it in a `debian:trixie` container (job `rescue-system`) and
puts it together with the app into **Unbrick-USB.zip** (job `usb-zip`). The zip has no top folder: what is inside
goes straight onto the top of the stick.

`packages.txt` lists what is in the system; `rootfs/` is copied over it (the start-up screen, quiet boot,
network settings).

## Secure Boot and the 2026 certificate change

Microsoft signs shim (the first program a PC with Secure Boot starts from a Linux stick). Its first signing
certificate, **Microsoft Corporation UEFI CA 2011**, expired on 27 June 2026; the replacement is **Microsoft
UEFI CA 2023**. PCs trust whichever of the two is in their firmware's `db` list: older PCs usually have only
2011, new and updated PCs have 2023 (often both).

The shim used here is Debian 13's `shim-signed 1.51~1+deb13u1` (shim 16.1), which is **signed twice**: once
under the 2011 CA and once under the 2023 CA. Firmware accepts it if either certificate is trusted, so the same
stick starts on old and new PCs. `test-boot.sh` proves both in QEMU: an "old PC" with only the 2011 keys and a
"new PC" with only the 2023 keys both reach the countdown with Secure Boot on.

The firmware does not check expiry dates when starting a program, so the 2011 signature keeps working after
June 2026 on PCs that still trust it. What happens otherwise:

| The PC | Result |
|---|---|
| Trusts 2011, 2023 or both (almost all PCs sold with Windows 8 to 11) | Starts, Secure Boot on |
| Does not trust Microsoft's third-party CA at all (some Secured-core and Arm laptops: "Allow Microsoft 3rd party UEFI CA" is off in the firmware settings) | The firmware refuses the stick (often a "Secure Boot violation" message, or it just skips it). Turn that setting on, or turn Secure Boot off for the repair. `test-boot.sh` checks this case too ("locked PC") |
| Firmware too buggy to read a second signature (rare; Debian keeps a list at wiki.debian.org/SecureBoot/BuggyFirmware) | Same as above |
| A future Debian shim signed only with the 2023 CA | Would not start on old PCs without the 2023 update. Keep the dual-signed shim until Debian stops shipping it; update the PC's firmware (Windows Update or the maker's BIOS update) to get the 2023 certificates |
| A PC whose `dbx` (revocation list) has a newer SBAT level than this shim/GRUB | Shim stops with a "SBAT self-check failed" or "Security Policy Violation" message. Download the latest Unbrick-USB.zip (newer Debian start-up files) |

Shim only runs programs signed by Debian (GRUB, kernel, MOK manager), so nothing extra has to be approved on
screen. Kernel modules are Debian-signed too; with Secure Boot on the kernel is in "lockdown" mode, which the
repair tools do not need to get around.

## Intel Macs (the Option-key screen)

Switch the Mac off, plug the stick straight into it, press power and hold **Option** at once until the disks appear.
Unbrick shows as **EFI Boot** (often an orange icon), never under the stick's own name.

| What the Mac looks for | The drag-and-drop stick (this one) | The full stick (`build.sh`, `build-mac.sh`) |
|---|---|---|
| A FAT or Mac-format partition. Macs can't start from exFAT or NTFS | One FAT32 partition | The big partition is exFAT, which the Mac skips. Only Ventoy's own small FAT partition can appear |
| `EFI/BOOT/BOOTX64.EFI` at the top of it | Yes, if the files were copied to the top of the stick | Yes, Ventoy's own |
| Partition style | Old-style (MBR), as sticks are sold; GPT works too | MBR; `GPT=1 ./build.sh` makes GPT |
| Secure Boot | Macs before 2018 have none, so nothing to switch off. Macs with a T2 chip: see Limits | The same |

So a 2013 to 2015 MacBook that doesn't show the stick usually has one of these: the stick is **exFAT** (most sticks of
64 GB and more), the files are inside an `Unbrick-USB` folder, the `EFI` folder is missing or half copied, the stick is
in a hub, or the Mac has a firmware password (it then asks for it first). `python3 ScanAndFix/stickcheck.py check` names
the first three. If only the full stick is ignored or stops at a black screen, use the drag-and-drop stick for that Mac:
Ventoy has an [open report](https://github.com/ventoy/Ventoy/issues/3787) of a 2012 MacBook Air and a 2015 MacBook Pro
doing that, and the drag-and-drop stick doesn't use Ventoy.

This layout starts in QEMU with firmware that has no Secure Boot. It has **not** been started on a real Mac yet.

## Limits

- **UEFI only.** Very old PCs (before about 2012) or PCs set to "Legacy/CSM only" cannot start from a FAT32 stick
  this way; use the full Ventoy stick (`build.sh`). Apple silicon Macs cannot start it at all. Intel Macs should
  (see above), but Macs with a T2 chip need "Allow booting from external media" and Secure Boot set to
  "No Security" in Startup Security Utility (they do not trust Microsoft's third-party certificate).
- **FAT32, not exFAT.** Sticks of 64 GB and more usually come as exFAT, which PC firmware cannot read. Use a
  stick of 32 GB or less (they come as FAT32), or format it as FAT32 first.
- Files must be on the **top** of the stick: `EFI`, `unbrick` and `ScanAndFix` next to each other, not inside
  an `Unbrick-USB` folder.
- Wi-Fi needs a supported chip: Intel, Realtek, Atheros/Qualcomm, Broadcom and MediaTek firmware is included.
  The Broadcom chip in most 2013 to 2015 MacBooks (BCM4360) has no free driver, so use a cable or a phone's USB sharing there.
- "Recover, and let me take the stick out" runs from memory: reports and recovered files are not kept on the stick.
  Wi-Fi details are not saved on the stick (they would be readable by anyone holding it).
- x86-64 is tested. arm64 builds but is untested: most Arm Windows laptops need device-specific Linux support
  and ship with Microsoft's third-party certificate turned off.
