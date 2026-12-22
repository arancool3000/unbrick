# Unbrick

A USB stick that checks and repairs computers: Windows PCs, Macs, Linux PCs and Raspberry Pis. PCs that won't start can start from the stick itself.

> **Work in progress.** What has really been tried:
> - The check and repair: on real Macs, and on Linux in virtual machines. The Windows version has had far less testing on real PCs.
> - Starting a dead PC from the stick has been tested in an emulator (a pretend PC), with Secure Boot on. Real PCs vary.
> - The tools for cars, consoles, TVs, Bambu printers, touch boards and dead motherboards were tested with stand-ins, not the real thing.
>
> Back up anything you can't lose before you press Fix.

## Start here

Open **Unbrick.exe** on Windows. On a Mac, open **Unbrick-Mac.zip**, then the Unbrick app inside it. On Linux and Raspberry Pi run `ScanAndFix/Start Here (Linux and Pi).sh`; without a screen it falls back to a text menu.

It asks for admin rights the normal way (Windows' "Allow changes?" box, the Mac's password dialog). The first time, a short setup lets you choose. After that it counts down 10 seconds and repairs what it safely can; press any key or click to stop it. You can switch the countdown off in Settings.

The Mac app isn't signed by Apple yet, so the first time, right-click it and choose Open. On macOS 15 or later, go to System Settings > Privacy & Security and choose Open Anyway.

On an older Intel Mac (macOS 10.15 Catalina or 11 Big Sur, e.g. a 2013 MacBook), open **Unbrick-mac-intel.zip** instead. [Guide/Old-Mac.md](Guide/Old-Mac.md) covers testing on one, booting the stick on it, and running the scan over SSH.

**Do this once:** with internet, press **Settings > Check the stick > Update**. It fetches the virus definitions. The virus scanner can't scan without them, and the download may not include them.

## What's on the stick

| Folder | What it does |
|---|---|
| `ScanAndFix/` | One-click scan and repair for **Windows** (`.bat`), **Mac** (`.command`) and **Linux / Raspberry Pi** (`.sh`) |
| `Tools/` | The ClamAV virus scanner for each system, and 7-Zip for Windows. TestDisk/PhotoRec and phone tools are in the full edition, or downloaded later |
| `Quarantine/` | Anything the scan flags, locked in an encrypted archive (password `infected`) so it can't run |
| `Reports/` | A plain-English report of every scan |
| `Guides/fix/` | Step-by-step guides for everyday problems. *More tools > Fix assistant* finds the right one |
| `EFI/`, `unbrick/` | What a PC starts from when its own system won't. The full edition has a Ventoy menu instead, with Hiren's BootCD PE and SystemRescue |

## What Scan & Fix checks

- Disk health and free space
- File system errors (a read-only check first)
- Windows: system image (DISM) and system files (SFC), recent blue screens and the crash dumps behind them
- Linux / Pi: installed files whose contents no longer match their package (a sign of SD card corruption), failed services, half-finished installs, Raspberry Pi under-voltage and overheating
- Startup programs, stopped services and recently crashed apps
- Viruses (ClamAV once its definitions are on the stick, plus Microsoft Defender on Windows)

**Check only** changes nothing. **Repair** makes the safe fixes by itself, including locking flagged files in quarantine.

Started from the stick, it can repair Linux disks and start-up files. For Windows it marks a damaged disk so Windows checks it at its next start, and *More tools > Boot doctor* can repair the start-up files. It can't open a disk locked with BitLocker, and it never changes a Mac's disk.

**Printers:** "my printer won't print"? *More tools > Printer doctor (paper)* (`ScanAndFix/paperprinter.py`) checks each link in turn: the queue, whether the printer can be reached (including a printer that changed its IP address), what the printer reports (paper, jams, ink and toner levels) and the driver. It then fixes what it safely can. See [Guide/Printers-paper.md](Guide/Printers-paper.md).

**Cars too:** plug a £10 ELM327 OBD-II adapter into the car and run *More tools > Car doctor* (`ScanAndFix/cardoctor.py`): check-engine codes in plain English, battery, live sensors and MOT readiness. Tested with a pretend adapter, not yet a real car. See [Guide/Cars.md](Guide/Cars.md).

## It learns

If you use the AI helper in the text menu (Mac and Linux; it needs your own Claude or ChatGPT app or key), the stick saves what the scan found, which commands ran and whether it worked. Next time, matching cases are given to the AI. User names, computer names, home folders, IP and MAC addresses are stripped as far as possible before saving. Cases stay on your stick (`Learned/`) unless you switch on community sharing by hand; it is off by default. The AI you choose does see the whole scan report. [What Unbrick contacts](Guides/Privacy%20and%20trust.md) has the full list.

## Antivirus quarantine

A scanner can be wrong, so a copy of every flagged file is kept. Each one is:

1. analysed: file type, size, SHA-256, code signature and dates, plus a VirusTotal link;
2. locked in an encrypted archive in `Quarantine/` so it can't run or spread;
3. removed from the computer. **Repair** does this by itself; the text menu's "ask me before each fix" asks first; **Check only** leaves it alone.

To get a file back, open its archive with the password `infected`.

Your own antivirus may flag the `Quarantine/` folder when the stick is plugged in. That's expected.

## Make one with just your phone

Computer won't start and your phone is all you have? On the phone, download **Unbrick-USB.zip** from the
[latest release](https://github.com/arancool3000/unbrick/releases), tap it in the Files app to unzip, and copy
everything inside the **Unbrick-USB** folder onto the top of any FAT32 USB stick (16 or 32 GB sticks already are). Plug the stick
into the broken computer and press its boot menu key (Dell F12, HP F9, Lenovo F12...). No other computer, installer
or partitioning needed. Step by step, with formats and adapters: [Guide/Phone.md](Guide/Phone.md). The website in
`docs/` is the same guide for phones.

## Build your own stick (full edition)

The full edition adds a Ventoy boot menu with Hiren's BootCD PE, a Windows rescue desktop that is too big for the phone edition (4.6 GB; FAT32 can't hold a file of 4 GB or more), and room for a Windows install image. Three sizes:

| Size | Used | Adds |
|---|---|---|
| **16 GB** | ~8 GB | Hiren's BootCD PE, SystemRescue, Rescuezilla (disk imaging), MemTest86+ (RAM test), ClamAV + definitions, TestDisk/PhotoRec, Android platform-tools, Raspberry Pi OS image, driver installer |
| **32 GB** | ~8 GB + your Windows image | Room for a Windows 11 install image and the essential driver packs (you download both yourself) |
| **64 GB** | | Room for a full offline driver library and iPhone firmware (you download both yourself) |

Build it from whatever computer you have. The builder downloads the files, installs the Ventoy boot menu and copies everything on. Downloading needs no stick; building **erases the stick**.

- **Windows and Mac builders** check each download against `build-downloads.txt`. A file with a fixed version that doesn't match is set aside in `downloads/rejected/`, never used. They refuse the disk your computer runs from and internal drives, and ask you to type the drive's name and size. They also add a small offline AI (Qwen 2.5), which is often wrong: treat it as a hint.
- **The Linux builder is more trusting.** It doesn't check fingerprints, it only asks you to type ERASE, and it will erase **whatever disk you name**. Check the name with `lsblk` first.

**Windows** (PowerShell 5.1, built in to Windows 10 and 11; asks for administrator rights when it writes the stick):

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1 -List         # which sticks can be used
powershell -ExecutionPolicy Bypass -File build.ps1 16            # download only
powershell -ExecutionPolicy Bypass -File build.ps1 16 E          # build on the stick E:. E: is WIPED.
powershell -ExecutionPolicy Bypass -File build.ps1 32 E -WindowsIso C:\Users\you\Downloads\Win11.iso
```

It uses Ventoy's own Windows installer in its command-line mode. A stick with no drive letter: `-Disk 3` (number from `-List`).

**Mac** (macOS 12 or later; asks for your password when it writes the stick):

```bash
./build-mac.sh list                # which drives can be used
./build-mac.sh 16                  # download only
./build-mac.sh 16 disk4            # build on disk4. disk4 is WIPED.
WIN_ISO=~/Downloads/Win11.iso ./build-mac.sh 32 disk4
```

Ventoy has no Mac installer, so `build-mac.sh` makes the same writes Ventoy's Linux installer makes (its boot code, partition table and boot partition, taken from Ventoy's official package), formats the stick with the Mac's own exFAT formatter, and reads the boot menu back to check the stick kept every byte.

**Linux or Raspberry Pi**:

```bash
git clone https://github.com/arancool3000/unbrick.git
cd unbrick
./build.sh 16                      # download only
sudo ./build.sh 16 /dev/sdX        # build the stick. /dev/sdX is WIPED. Check with lsblk first!
sudo WIN_ISO="$HOME/Win11.iso" ./build.sh 32 /dev/sdX   # add a Windows image you downloaded from microsoft.com
```

Windows install images and Microsoft tools can't be redistributed, so you download those yourself.

## Fetching the extras

The download for a phone leaves out some extras: driver and phone tools, TestDisk/PhotoRec for Windows and Raspberry Pi OS. Virus definitions also need fetching (see [Start here](#start-here)). The **Start Here** files in `ScanAndFix/` fetch what's missing in the background, most important first. Opening Unbrick.exe or the Mac app directly doesn't; use the commands below. Repairs start straight away with what's already there and use the new files next time.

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

`verify` tells you if the repair scripts were changed; it doesn't stop you running them. In the app it's **Settings > Check the stick**. Updates are checked against the release's signed fingerprints before anything is replaced; the old files go to `Backups/`. `update` also refreshes the virus definitions.

## Limits

- It can't fix broken hardware or recover data that has been fully overwritten. On most SSDs, deleted files are often gone for good.
- It never bypasses passwords, activation, Activation Lock or phone locks.
- Recover files and Protect & heal don't run on Windows yet; use Deep Recovery there.
- Apple silicon Macs can't boot from it. Open the Unbrick app on the Mac instead, or use Apple's Recovery Mode.
- Nothing can make a stick start by itself on a running computer (USB autorun was removed years ago for security). Hands-free repair works by **booting** from the stick.

## Third-party tools

Downloaded by the builders (`build.sh`, `build.ps1`, `build-mac.sh`), not stored in this repository: [Ventoy](https://github.com/ventoy/Ventoy), [Hiren's BootCD PE](https://www.hirensbootcd.org), [SystemRescue](https://www.system-rescue.org), [ClamAV](https://www.clamav.net), [TestDisk & PhotoRec](https://www.cgsecurity.org), [7-Zip](https://www.7-zip.org). Each keeps its own licence.

## Licence

MIT, for the scripts in this repository.

## 3D printers (printer doctor)
`ScanAndFix/printerdoctor.py` talks to a printer on its USB cable (M115/M503/M105/M119), saves its settings to `Printer/Backups/` first and explains faults; `selftest-files` writes a safe self-test print per printer family to `Printer/`; `prepare-firmware <model>` lays out official Creality firmware for the printer's updater. Guide: `Guide/Printers.md`. Tests: `python3 tests-printer/test_printer.py`.

## Bambu Lab printers (Bambu doctor)
`ScanAndFix/bambudoctor.py` finds X1/P1/A1 printers on the network, reads their status the official LAN way (MQTT over TLS, user `bblp`, the access code typed in a masked box and passed on stdin) and explains heaters, AMS, and HMS codes with Bambu's fix and wiki link. Tested against a pretend printer, not yet a real one. Fix (after an on-screen confirm) checks the printer's microSD card and lays out official offline firmware. Never moves or heats the printer. Guide: `Guide/Bambu.md`. Tests: `python3 tests-bambu/test_bambudoctor.py`.
