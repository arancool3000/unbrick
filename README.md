# Unbrick

A USB stick that checks and repairs computers: Windows PCs, Macs, Linux PCs and Raspberry Pis. PCs that won't start can start from the stick itself.

> **Work in progress.** What has really been tried:
> - The check and repair: on real Macs, and on Linux in virtual machines. The Windows version has had far less testing on real PCs.
> - Starting a dead PC from the stick: in an emulator (a pretend PC), with Secure Boot on. Real PCs vary.
> - The tools for cars, consoles, TVs, printers, touch boards, phones and dead motherboards: mostly with stand-ins, not the real thing.
>
> Copy anything you can't lose before you press Repair.

## Get it

You need a USB stick of 16 or 32 GB. A phone is enough, no other computer needed.

1. Download **Unbrick-USB.zip** from the [latest release](https://github.com/arancool3000/unbrick/releases/latest) (about 1.3 GB) and unzip it.
2. Copy everything **inside** the **Unbrick-USB** folder onto the top of the stick.

[Guide/Phone.md](Guide/Phone.md) has every step for iPhone and Android, which adapter you need, and what to do with a bigger or older stick. Keep the files together: the app needs the folders next to it.

## Use it

**The computer still starts:** plug the stick in and open

- **Windows:** `Unbrick.exe`
- **Mac with Apple silicon** (M1 or later): `Unbrick-Mac.zip`, then the app inside it.
- **Mac with an Intel processor:** `Unbrick-mac-intel.zip`, then the app inside it. More about these: [Guide/Old-Mac.md](Guide/Old-Mac.md).
- **Linux, Raspberry Pi:** `ScanAndFix/Start Here (Linux and Pi).sh`. Without a screen it opens a text menu.

Which Mac is it? Apple menu > About This Mac says Chip (Apple silicon) or Processor (Intel). Apple hasn't signed the app yet, so the first time, right-click it and choose Open; on macOS 15 or later, go to System Settings > Privacy & Security and choose Open Anyway.

It asks for the administrator password the normal way. The first time, a short setup lets you choose what it may do. After that it counts down 10 seconds and repairs what it safely can. Any key or click stops it, and Settings can switch the countdown off.

**The computer won't start:** plug the stick in, switch it on and press the boot menu key straight away (Dell F12, HP F9, Lenovo F12, Intel Mac hold Option; [all the keys](Guide/Phone.md#5-start-the-broken-computer-from-the-stick)).

**Do this once:** with internet, press **Settings > Check the stick > Update**. It fetches the virus definitions. The virus scanner can't scan without them, and the download may not include them.

## What it does

**Check only** changes nothing. **Repair** makes the safe fixes by itself. Both look at:

- the disk's health, free space and file system errors
- Windows system files, blue screens and what caused them
- on Linux and Raspberry Pi: damaged system files, failed services, half-finished installs, weak power and overheating
- programs that start by themselves, stopped services and apps that keep crashing
- viruses (ClamAV, plus Microsoft Defender on Windows)

**More tools** has one card for each everyday problem: no internet, no sound, a slow computer, a printer that won't print, deleted files, a forgotten password and many more. **Not sure which?** Type the problem in **Fix assistant** and it finds the guide and the tool.

**Started from the stick**, it can repair Linux disks and start-up files. For Windows it marks a damaged disk so Windows checks it at its next start, and **More tools > Boot doctor** can repair the start-up files. It can't open a disk locked with BitLocker, and it never changes a Mac's disk.

## If it flags a file, or you want something back

A virus scanner can be wrong, so a flagged file is never just deleted. It is locked in an encrypted archive in `Quarantine/` so it can't run, with a note of what it is, then taken off the computer. **Check only** leaves it where it is. To get it back, open the archive with the password `infected`. Your own antivirus may complain about that folder. That's expected.

Many tools have an **Undo** button. **More tools > Undo the last change** finds the update, driver or app that started the trouble. Not every change can be reversed; each card says so.

## Privacy

Your files stay on your computer and reports stay on the stick, unless you choose to send something. One exception, on Windows: switching Guardian on lets Microsoft Defender send Microsoft samples of suspicious files. [What Unbrick contacts, and when](Guides/Privacy%20and%20trust.md) has the full list. In short: an AI is asked only if you set one up yourself, and it then sees the report or question you send. Sharing what worked with other people's sticks is off until you switch it on.

## Limits

- It can't fix broken hardware, or bring back data that has been overwritten. On most SSDs, deleted files are often gone for good.
- It never gets round passwords, Windows activation, Activation Lock or phone locks.
- **Recover files** and **Protect & heal** don't run on Windows yet. Use **Deep Recovery** there.
- Macs with Apple silicon (M1 and later) can't start from it. Open the app on the Mac instead, or use Apple's Recovery.
- Nothing can make a stick start by itself on a running computer: USB autorun was removed years ago, for security.

## Guides

| Problem | Guide |
|---|---|
| Everyday problems, one page each | `Guides/fix/`, or ask **Fix assistant** |
| It worked yesterday | [Undo the last change](Guide/Undo.md) |
| Forgotten password or recovery key | [Passwords](Guide/Passwords.md) |
| A failing disk | [Disk guard and emergency copy](Guide/DISKGUARD.md) |
| Files that are damaged | [Repair broken files](Guide/BrokenFiles.md) |
| Browser, updates, sound, Wi-Fi | [Everyday app repairs](Guide/Apps.md) |
| The printer won't print | [Paper printers](Guide/Printers-paper.md), [3D printers](Guide/Printers.md), [Bambu Lab](Guide/Bambu.md) |
| Other devices | [Chromebooks](Guide/Chromebook.md), [consoles and TVs](Guide/Consoles-and-TVs.md), [cars](Guide/Cars.md), [memory cards and gadgets](Guide/Gadgets.md) |
| A server or Raspberry Pi at home | [Self-hosted servers](Guide/SelfHosted.md) |

## What's on the stick

| Folder | What it is |
|---|---|
| `ScanAndFix/` | Unbrick's own tools |
| `Tools/` | The virus scanner for each system, and 7-Zip for Windows |
| `Guide/`, `Guides/` | The guides |
| `Reports/` | A plain-English report of every check |
| `Quarantine/` | Flagged files, locked |
| `Learned/` | What worked before, if you used the AI helper |
| `EFI/`, `unbrick/` | What a PC starts from when its own system won't |

## Is my stick genuine? Keeping it up to date

Every released stick carries `MANIFEST.sha256` (a fingerprint of each of its own files) and `VERSION`.

```bash
python3 ScanAndFix/selfcheck.py verify    # changed, missing or added files, in plain words
python3 ScanAndFix/selfcheck.py update    # download only what changed in the latest release, check it, keep a backup
```

`verify` tells you if the repair scripts were changed; it doesn't stop you running them. In the app it's **Settings > Check the stick**. Updates are checked against the release's signed fingerprints before anything is replaced; the old files go to `Backups/`. `update` also refreshes the virus definitions.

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

The download leaves out some extras: driver and phone tools, TestDisk/PhotoRec for Windows, Raspberry Pi OS and sometimes the virus definitions. The **Start Here** files in `ScanAndFix/` fetch what's missing in the background, most important first. Opening Unbrick.exe or the Mac app directly doesn't; use the commands below. Repairs start straight away with what's already there and use the new files next time.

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

## Third-party tools

Downloaded by the builders (`build.sh`, `build.ps1`, `build-mac.sh`), not stored in this repository: [Ventoy](https://github.com/ventoy/Ventoy), [Hiren's BootCD PE](https://www.hirensbootcd.org), [SystemRescue](https://www.system-rescue.org), [ClamAV](https://www.clamav.net), [TestDisk & PhotoRec](https://www.cgsecurity.org), [7-Zip](https://www.7-zip.org). Each keeps its own licence.

## Licence

MIT, for the scripts in this repository.
