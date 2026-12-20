# repair-stick

A 16 GB USB stick that scans and repairs computers: Windows and Linux PCs, Raspberry Pis, and (from a working Mac) any drive you plug in.

> **Work in progress.** The Scan & Fix tools and antivirus quarantine work today. Hands-free repair on boot, driver updates, fuzzy deleted-file recovery and the offline AI helper are being built.

## What's on the stick

| Folder | What it does |
|---|---|
| `ScanAndFix/` | One-click scan and repair for **Windows** (`.bat`), **Mac** (`.command`) and **Linux / Raspberry Pi** (`.sh`) |
| `Tools/` | Portable rescue tools for each system: ClamAV antivirus, TestDisk/PhotoRec, 7-Zip |
| `Quarantine/` | Anything the scan flags, locked in an encrypted archive (password `infected`) so it can't run |
| `Reports/` | A plain-English report of every scan |
| boot menu (Ventoy) | Hiren's BootCD PE (Windows rescue desktop) and SystemRescue (Linux rescue system) |

## What Scan & Fix checks

- Disk health and free space
- File system errors (read-only check first; repairs ask before running)
- Windows: system image (DISM) and system files (SFC), recent blue screens and the crash dumps behind them
- Linux / Pi: installed files whose contents no longer match their package (a sign of SD card corruption), failed services, half-finished installs, Raspberry Pi under-voltage and overheating
- Startup programs, stopped services and recently crashed apps
- Viruses (ClamAV, plus Microsoft Defender on Windows)

Safe fixes run automatically. Anything risky asks first.

## It learns

Every AI-assisted repair is saved on the stick as an anonymised case: what the scan found, which commands ran, and whether it fixed the computer (you're asked at the end). Before the next repair, matching cases are given to the AI, best results first, so fixes that worked are tried first and fixes that failed are avoided. User names, computer names, home folders, IP and MAC addresses are stripped before saving. Cases stay on your stick (`Learned/`) and are never uploaded.

## Antivirus quarantine

Flagged files are never deleted automatically. Each one is:

1. analysed: file type, size, SHA-256, code signature and dates, plus a VirusTotal link;
2. locked in an encrypted archive in `Quarantine/` so it can't run or spread;
3. deleted from the computer only if you say yes.

Your own antivirus may flag the `Quarantine/` folder when the stick is plugged in. That's expected.

## Build your own stick

You need a Linux computer (a Raspberry Pi works) for the final step, because Ventoy has no Mac version.

```bash
git clone https://github.com/arancool3000/repair-stick.git
cd repair-stick
./build.sh /dev/sdX        # sdX = your USB stick. It is WIPED.
```

`build.sh` downloads every third-party tool from its official site (about 5 GB), installs Ventoy on the stick and copies everything across. Without a device it only downloads.

## Limits

- It can't fix broken hardware or recover data that has been fully overwritten.
- Apple silicon Macs can't boot from it. Run `Mac - Scan and Fix.command` on the Mac instead, or use Apple's Recovery Mode.
- Nothing can make a stick start by itself on a running computer (USB autorun was removed years ago for security). Hands-free repair works by **booting** from the stick.

## Third-party tools

Downloaded by `build.sh`, not stored in this repository: [Ventoy](https://github.com/ventoy/Ventoy), [Hiren's BootCD PE](https://www.hirensbootcd.org), [SystemRescue](https://www.system-rescue.org), [ClamAV](https://www.clamav.net), [TestDisk & PhotoRec](https://www.cgsecurity.org), [7-Zip](https://www.7-zip.org). Each keeps its own licence.

## Licence

MIT, for the scripts in this repository.
