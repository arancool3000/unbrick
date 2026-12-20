# Unbrick

A 16 GB USB stick that scans and repairs computers: Windows and Linux PCs, Raspberry Pis, and (from a working Mac) any drive you plug in.

> **Work in progress.** The Scan & Fix tools and antivirus quarantine work today. Hands-free repair on boot, driver updates, fuzzy deleted-file recovery and the offline AI helper are being built.

## Start here

Unbrick is a real app, not a web page: open **Unbrick.exe** on Windows or **Unbrick.app** on a Mac, both at the top of the stick. It asks for admin rights the normal way (Windows' "Allow changes?" box, the Mac's password dialog), shows a 10-second countdown, then repairs everything safe by itself. Click **Let me choose** for every tool. On Linux and Raspberry Pi run `ScanAndFix/Start Here (Linux and Pi).sh`; without a screen it falls back to a text menu.

The Mac app isn't signed by Apple yet, so the first time, right-click it and choose Open.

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

Three sizes. Every size covers the everyday problems; bigger sticks add what's needed to fix things fully offline.

| Size | Used | Adds |
|---|---|---|
| **16 GB** | ~8 GB | Hiren's BootCD PE, SystemRescue, Rescuezilla (disk imaging), MemTest86+ (RAM test), ClamAV + definitions, TestDisk/PhotoRec, Android platform-tools, Raspberry Pi OS image, driver installer, offline AI (Qwen 2.5 1.5B via llama.cpp) |
| **32 GB** | ~11 GB + your Windows image | Stronger offline AI (Qwen 2.5 3B), room for a Windows 11 install image (offline DISM repair and reinstall) and the essential driver packs |
| **64 GB** | | Room for the full offline driver library and iPhone firmware |

You need a Linux computer (a Raspberry Pi works) for the last step, because Ventoy has no Mac version.

```bash
git clone https://github.com/arancool3000/unbrick.git
cd unbrick
./build.sh 16                      # download only
sudo ./build.sh 16 /dev/sdX        # build the stick. /dev/sdX is WIPED.
WIN_ISO=~/Win11.iso sudo ./build.sh 32 /dev/sdX   # add a Windows image you downloaded from microsoft.com
```

Windows install images and Microsoft tools can't be redistributed, so you download those yourself.

## A stick made on a phone finishes itself

The download for a phone has to stay small, so it leaves out the big extras: virus definitions, the offline AI
model, driver and phone tools, Pi OS, and the apps if they're missing. The first time the stick is opened on a
computer with internet (Windows, Mac, Linux, or the rescue system), it fetches them by itself in the background,
most important first (virus definitions first). Repairs start straight away with what's already there and use the
new files next time.

- Every file comes from its official source and is checked against its SHA-256 (the virus definitions are checked
  by ClamAV's own signature). A damaged download is thrown away; a broken one carries on where it stopped, even on
  another computer.
- No internet: nothing is downloaded, repairs that need nothing extra still run, and the missing items are listed.
- Small sticks get the most important items that fit; FAT32 sticks never get a file over 4 GB in one piece.
- Only missing files are added: a file already on the stick (say, a newer app from the release) is never replaced.
- While it downloads, the computer may say the stick is in use when you eject it. `finish-stick stop` ends the
  download so the stick can be ejected; it carries on next time.
- The list of extras is `ScanAndFix/components.json`. Results: `Reports/stick-finishing.txt`.

```bash
bash ScanAndFix/finish-stick.sh            # what's there and what's missing (Mac, Linux)
bash ScanAndFix/finish-stick.sh fetch      # download what's missing now
bash ScanAndFix/finish-stick.sh stop       # stop a background download, so the stick can be ejected
powershell -ExecutionPolicy Bypass -File ScanAndFix\finish-stick.ps1 fetch   # Windows
```

## Is my stick genuine? Keeping it up to date

Every released stick carries `MANIFEST.sha256` (a fingerprint of each of its own files) and `VERSION`.

```bash
python3 ScanAndFix/selfcheck.py verify    # changed, missing or added files, in plain words
python3 ScanAndFix/selfcheck.py update    # download only what changed in the latest release, check it, keep a backup
```

If the repair scripts themselves were changed, the stick says so and refuses to repair (`--force` overrides, for your own edits). Updates are checked against the release's fingerprints before anything is replaced; the old files go to `Backups/`. `update` also refreshes the virus definitions.

## Limits

- It can't fix broken hardware or recover data that has been fully overwritten.
- Apple silicon Macs can't boot from it. Run `Mac - Scan and Fix.command` on the Mac instead, or use Apple's Recovery Mode.
- Nothing can make a stick start by itself on a running computer (USB autorun was removed years ago for security). Hands-free repair works by **booting** from the stick.

## Third-party tools

Downloaded by `build.sh`, not stored in this repository: [Ventoy](https://github.com/ventoy/Ventoy), [Hiren's BootCD PE](https://www.hirensbootcd.org), [SystemRescue](https://www.system-rescue.org), [ClamAV](https://www.clamav.net), [TestDisk & PhotoRec](https://www.cgsecurity.org), [7-Zip](https://www.7-zip.org). Each keeps its own licence.

## Licence

MIT, for the scripts in this repository.
