# Make an Unbrick stick with just your phone

For when the computer won't start and the phone is all you have. No other computer, no installer, no partitioning:
download one zip, unzip it, copy the files onto a USB stick, plug the stick into the broken computer and start from it.

The same stick also works inside a computer that still starts: plug it in and open **Unbrick.exe** (Windows),
**Unbrick-Mac.zip** then the app it unpacks (Mac), or `ScanAndFix/Start Here (Linux and Pi).sh` (Linux).

The website (`docs/index.html`) is the short version of this page, for people who arrive from a search.

## What you need

- A USB stick, **16 or 32 GB** is easiest (see [the format](#4-is-the-stick-fat32)). Anything on it stays, unless you
  have to erase it. **Exception:** if the stick was used for something that starts computers (a Windows installer,
  another rescue tool), it already has an EFI folder, and the computer would start that instead. Erase it first.
- A way to plug the stick into the phone (see [connectors](#connectors)).
- About twice the download size free on the phone (the zip, plus the unzipped folder), and Wi-Fi.

## The four steps

### 1. Download

Tap **Download for your phone** on the website. It downloads `Unbrick-USB.zip` from the latest GitHub release.

- **iPhone (Safari):** tap Download when asked. The file goes to the Files app > Downloads (in iCloud Drive or On My
  iPhone, depending on Settings > Apps > Safari > Downloads). Safari doesn't unzip it by itself.
- **Android (Chrome):** the file goes to the Download folder. Chrome may offer "Open"; ignore it.

### 2. Unzip

Open the **Files** app (iPhone), **Files by Google** or **My Files** (Samsung), go to Downloads and tap
`Unbrick-USB.zip`.

- **iPhone:** tapping the zip unzips it straight away into a folder.
- **Android (Files by Google):** a list of what's inside appears; tap **Extract**, then **Done**. Leave "Delete ZIP
  file" unticked until the stick is made.
- **Samsung My Files:** tap the zip, then **Extract**.

You end up with a folder called **Unbrick-USB**. (Why the zip is built this way: [Zip layout](#zip-layout).)

### 3. Copy to the stick

Plug the stick into the phone. Open the **Unbrick-USB** folder, **select everything inside it**, and copy it to the
top of the stick.

**iPhone**
1. Files > Downloads > open **Unbrick-USB**.
2. Tap **···** (top right) > **Select** > **Select All**.
3. Tap **···** (bottom right) > **Copy**.
4. Tap **Browse**, then the stick under Locations. Touch and hold an empty space > **Paste**.

**Android (Files by Google)**
1. Downloads > open **Unbrick-USB**.
2. Touch and hold one item, then tap **Select all** at the top.
3. Tap **⋮** > **Copy to** > the USB drive > **Copy here**.

**Samsung My Files:** tick **All**, **Copy**, open USB storage, **Copy here**.

**Check:** open the stick. A folder called **EFI** must be at the top. If you copied the whole Unbrick-USB folder
instead, that's fine: open it on the stick and **move only the EFI folder** to the top of the stick. Unbrick finds
the rest of its files inside the folder.

**Other things you might see:**
- `Unbrick-USB.zip` on the stick: that's the zipped file. Go back to step 2, then copy what's inside the folder.
- A folder called **EFI 2** (iPhone), or the phone asks to **Replace** or **Skip** files (Android): the stick already
  had an EFI folder. Erase the stick (step 4) and copy again. Unbrick's check spots this too.
- Two folders, **Unbrick-USB** and **Unbrick-USB 2**: you downloaded twice. Delete both and the zips, and start again
  from step 1, so you don't copy a half-finished one.

Wait for the copy to finish before unplugging (iPhone: the progress circle in the corner disappears; Android: the
notification goes away). There's no "eject" on a phone; finishing the copy is enough.

### 4. Is the stick FAT32?

A computer can only **start** from a FAT32 (or FAT16) stick: PC firmware can't read exFAT or NTFS. Inside a computer
that already runs, any format works.

| Stick | Usually comes as | What to do |
|---|---|---|
| 16 or 32 GB | FAT32 | Nothing |
| 64 GB or more | exFAT | Erase it as FAT32 on an iPhone, or use a smaller stick |
| Used on a Windows PC before | sometimes NTFS | Phones can't open NTFS: erase it |

**Erasing deletes everything on the stick.** Do it before step 3.

**iPhone (iOS 18 or later):** Files > **Browse** > touch and hold the stick > **Erase** > Format **MS-DOS (FAT)** >
**Erase**. (ExFAT and APFS, the other choices, won't start a computer.) This works for big sticks too.

**Android:** Settings > Storage > choose the USB drive > **⋮** > **Format**. (Samsung: Settings > Battery and device
care > Storage > ⋮ > Advanced > USB storage > Format.) Android picks the format itself: **FAT32 up to 32 GB, exFAT
for anything bigger**, with no choice. So on Android, use a stick of 32 GB or less.

Neither phone shows the current format clearly. If the stick is 32 GB or smaller and new, it's FAT32. If you're not
sure, erasing settles it. Once the stick is in a running computer, Unbrick's "Can this stick start a computer?" check
(`ScanAndFix/stickcheck.py`) tells you the format and moves the EFI folder to the top if needed.

### 5. Start the broken computer from the stick

Plug the stick into the computer, switch it on, and tap the boot menu key straight away and repeatedly:

| Maker | Key |
|---|---|
| Dell | F12 |
| HP | F9, or Esc then F9 |
| Lenovo | F12 (Fn+F12 on some laptops), or the small Novo button/pinhole with the laptop off |
| Asus | F8 (desktops) or Esc (laptops) |
| Acer | F12 (if nothing happens: F2 > Main > "F12 Boot Menu" > Enabled) |
| MSI | F11 |
| Microsoft Surface | hold Volume Down, press and release power, keep holding until the logo |
| Intel Mac | hold Option (Alt) from the start-up sound, choose **EFI Boot** |
| Anything else | watch for "Press F12 for boot menu"; otherwise try F12, F11, F10, F9, F8, Esc |

**No key works?** When Windows fails to start twice in a row it shows the blue **Choose an option** screen (or hold
Shift while choosing Restart). Choose **Use a device** and pick the stick, or **Troubleshoot > Advanced options > UEFI
Firmware Settings**, and choose the stick in the boot list.

**It ignores the stick:** check the EFI folder is at the top and the stick is FAT32, and try another USB port (directly
on the computer, not a hub).

**"Secure Boot", "security violation", "did not authenticate"** (or it just starts as usual): Secure Boot is refusing
the stick. Press the settings key (usually F2, Del or F10; HP: Esc then F10), set **Secure Boot** to Disabled, save,
start from the stick and do the repair. **Switch Secure Boot back on before Windows starts again.** If Windows starts
while it's off, it may ask for a **BitLocker recovery key**; switching Secure Boot back on usually stops that, and
otherwise the key is in the Microsoft account at aka.ms/myrecoverykey (open it on the phone).

**Intel Macs from 2018 to 2020 (T2 chip)** refuse USB sticks until allowed once: hold Cmd+R at start-up, Utilities >
Startup Security Utility, enter the Mac's password, choose **No Security** and **Allow booting from external media**.

Macs with Apple silicon (M1 and later) and Chromebooks can't start from a USB stick at all (see
[Chromebook.md](Chromebook.md)).

## Connectors

| Phone | What plugs in |
|---|---|
| USB-C (iPhone 15 and later, almost every Android phone since about 2018) | A USB-C stick directly, or a normal (USB-A) stick through a small USB-C to USB-A adapter ("OTG"). A **dual stick** with both a USB-C and a USB-A end is the easiest: it fits the phone and every computer. |
| Lightning (iPhone 14 and older, iPhone SE) | Apple's **Lightning to USB 3 Camera Adapter**, with the phone's charger plugged into the adapter's Lightning port. Without power many sticks get "This accessory requires too much power". The older Lightning to USB Camera Adapter (no power port) and cheap copies often don't work with sticks. |

Honest notes:
- iPhones and iPads read FAT32, exFAT and APFS sticks with **one** partition. A stick built by `build.sh` (Ventoy,
  two partitions) doesn't show up on an iPhone; that is one more reason the phone edition doesn't use Ventoy.
- Phones generally can't use NTFS sticks.
- Some phones only turn on USB storage when the screen is unlocked. On Android, if the stick doesn't appear, pull down
  the notifications and tap the USB notification, or check Settings > Connected devices > USB.

## Zip layout

`Unbrick-USB.zip` holds exactly one folder, `Unbrick-USB/`, and inside it the stick as it should look:

```
Unbrick-USB/
  EFI/BOOT/BOOTX64.EFI     what a PC starts (must end up at the TOP of the stick)
  UNBRICK-USB.txt          says what the stick is; the boot menu and the checks find the files by it
  Unbrick.exe              the app for Windows
  Unbrick-Mac.zip          the app for Macs, still zipped (see below)
  ScanAndFix/  Tools/  Guide/  brand/  Reports/  Quarantine/  Learned/
  README.md  LICENSE  VERSION  MANIFEST.sha256
```

Why one folder: what each phone does with a zip (researched December 2026; not yet tried on real phones, see Limits):

| | iPhone Files | Files by Google | Samsung My Files |
|---|---|---|---|
| Where it unzips | next to the zip | next to the zip | next to the zip |
| Makes a folder? | yes ([Apple](https://support.apple.com/102532): "a folder is created containing the files"), named after the zip when the zip has several items at the top | [Google's help](https://support.google.com/files/answer/9048509) says the files land "in the same folder as the .zip"; other guides describe a folder named after the zip, so it varies by version | varies by version; usually a folder named after the zip |
| Symlinks | not kept on FAT32 | written out as small text files | written out as small text files |
| Long or odd names | fine (long names work on FAT32) | fine | fine |

So the only thing every phone agrees on is "you get a folder". With one folder inside the zip, people find exactly one
**Unbrick-USB** folder (sometimes inside another Unbrick-USB folder) instead of a dozen files spilled into
Downloads among everything else. The steps then say "copy what's inside", and both mistakes still work:

| What ends up on the stick | Running computer | Starting a dead computer |
|---|---|---|
| Files at the top (the steps) | works | works |
| `Unbrick-USB/...` folder, EFI moved to the top | works | works: the boot menu finds `UNBRICK-USB.txt` one folder down |
| `Unbrick-USB/Unbrick-USB/...`, EFI moved to the top | works | works: two folders down is searched too |
| `Unbrick-USB/...` with EFI still inside | works | **no**: the PC only looks at the top. `stickcheck.py fix` moves it, from any running computer |

How each part copes with a folder:
- **Boot menu:** `.github/scripts/grub-find-unbrick.cfg` looks for `UNBRICK-USB.txt` at the top, in `Unbrick-USB/`,
  `Unbrick-USB/Unbrick-USB/`, then any folder one or two down (e.g. "Unbrick-USB 2"), and sets `$ub` to that folder.
  The boot entries load their files from `${ub}`.
- **Start Here, Unbrick.exe, the Mac app:** they find `ScanAndFix/` relative to where they are, so a folder doesn't
  matter.
- **selfcheck.py** finds the files relative to itself; the updater already accepts a zip with a top folder.

Other packaging rules (enforced by `.github/scripts/usbzip.py`):
- **No symlinks.** A Mac `.app` is full of them and phones break them (Android writes each one out as a text file, so
  the app no longer opens). The app is shipped zipped, as `Unbrick-Mac.zip`; double-clicking it on a Mac unpacks a
  working app next to it.
- **No file of 4 GB or more** (FAT32's limit). Hiren's BootCD PE (4.6 GB) and a Windows install image can't be in the
  phone edition; they stay in the full (Ventoy) edition.
- **FAT32-safe names** (no `< > : " \ | ? *`, no trailing dots or spaces, no names that differ only in capitals) and
  paths short enough for Windows even when copied two folders deep.
- Big, already-compressed files (`.iso`, `.zip`, virus definitions) are **stored, not compressed**, so a phone unzips
  them as fast as it can copy.
- **`EFI/BOOT/BOOTX64.EFI` is the zip's very last file**, and `UNBRICK-USB.txt` records its fingerprint. A
  half-finished download that a phone unzips anyway then has no start-up file (the "EFI at the top" check fails, so
  people try again), and Unbrick's check can tell its own EFI folder from one left on the stick by something else.

## Size

The download is the stick's files plus the boot files. Today, without the start-up system, that's about 570 MB zipped
(the release's `Unbrick-Stick.zip`), most of it virus definitions (about 110 MB) and the virus scanners for each
system. The start-up system adds its own size on top. The website reads the real size from the release, so it's never
out of date. A phone needs roughly twice the download free; both copies can be deleted once the stick is made.

## Limits

- The phone behaviour above comes from Apple's and Google's help pages and guides, and the zip is tested with
  extractors that behave the same way (`tests-phoneflow.sh`), but not yet on a real iPhone and Android phone. Do that
  before the release is announced.
- The boot menu's folder search (`grub-find-unbrick.cfg`) hasn't run in a real GRUB yet; `tests-phoneflow.sh`
  checks the same search order in Python.
- Android can't make a stick over 32 GB FAT32. iPhones can, from iOS 18.
- Lightning iPhones need Apple's powered adapter, and some sticks draw too much power even then.
- **No start-up files are built yet.** CI's `Unbrick-USB.zip` has no `EFI/BOOT/BOOTX64.EFI` until the boot part
  (rescue system) lands, so today it only works inside a running computer; `tests-phoneflow.sh` says so in a NOTE.
  Don't publish the website before the zip can start a computer: its steps promise that.
- **Secure Boot.** Most PCs ship with it on, and it refuses anything not signed for it. The boot part should start
  through a Microsoft-signed shim (as Ubuntu and Debian do) with a current SBAT level, so most PCs start it without
  changing settings; the 2011 Microsoft certificates expired in 2026, so test on PCs with only the 2011 and only the
  2023 certificate. Some PCs (Secured-core) don't trust third-party loaders at all; for those the Secure Boot steps
  above are the only way.
- Windows on ARM laptops (Snapdragon) need `BOOTAA64.EFI`, which isn't included; they use the stick only while running.
- Phones can't check that the download is genuine. Only link to the GitHub release (the website does); a copy of the
  site elsewhere could hand out something else.

## For developers

```bash
python3 .github/scripts/usbzip.py prepare Unbrick-USB          # pack Mac apps, write UNBRICK-USB.txt, check FAT32 rules
python3 ScanAndFix/selfcheck.py manifest --stick Unbrick-USB   # fingerprints, after prepare
python3 .github/scripts/usbzip.py zip Unbrick-USB Unbrick-USB.zip
python3 .github/scripts/usbzip.py check Unbrick-USB.zip --need-boot
bash tests-phoneflow.sh                                        # unzips it the way phones do, onto a real FAT32 disk
python3 ScanAndFix/stickcheck.py check                         # on a stick: can it start a computer?
```
