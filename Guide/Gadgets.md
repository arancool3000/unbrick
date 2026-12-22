# Gadgets and hardware workarounds

Unbrick also rescues memory cards from gadgets, and works around failing hardware in software.
Below, `gadgets` means `bash ScanAndFix/fixers/gadgets/gadgets.sh` on a Mac or Linux / Raspberry Pi, and
`ScanAndFix\fixers\gadgets\gadgets.bat` on Windows. Run it as administrator (the app does this for you).

**Safety net.** `MODE=scan` changes nothing. `MODE=auto` (the app's countdown) only does fixes that can be undone.
Before any change, everything it can touch is copied to `Quarantine/gadgets/` on the stick: the card's boot area,
FATs and folders before a file system repair (byte for byte), a Linux card's `e2fsck` undo file, any file it replaces.
Nothing is deleted: removed files are moved to quarantine. Every run prints one line such as
`UNDO: ... gadgets.sh undo 2026-12-20_154255516-0caf`, and `gadgets undo` (latest run) puts it all back.
Undo first checks it is writing to the same card (volume serial, or the backed-up areas themselves), and a file
edited again after the fix is kept next to the backup instead of being overwritten. Stopping a run (Ctrl+C, closing
the window) opens the card again; running it again finishes the job, and running a fix twice changes nothing more.
A locked card, a full stick or a full card stops the step in plain words with the card untouched.
The one change undo can't reverse is `printer format`: it needs `--yes-format`, is skipped when the card is
already FAT32 with 4 KB clusters, and keeps a copy of the card's files.

## Memory cards (`gadgets`, or `gadgets detect` to only look)

The card's folder layout tells which device it came from, even when the computer can't open the card.

| Card from | How it is recognised | What Unbrick does |
|---|---|---|
| Nintendo Switch | `Nintendo/Contents`, `save`, `Album` | Repair FAT32/exFAT. Removes Mac `._` files. Restores the **archive flag** a Mac copy strips from the Switch's split files (`*.nca` folders): the usual cause of "corrupted data" after copying a card on a Mac. |
| GoPro | `DCIM/100GOPRO`, `MISC/version.txt` | Repair the card, check every video, copy damaged ones off (the card is untouched), notes the camera's low-res `.LRV` copy, hands the damaged videos to the broken-files fixer. Use GoPro's own in-camera repair first. |
| DJI drone | `DCIM/100MEDIA` + `DJI_` files | As GoPro (`.LRF` low-res copies). |
| Dash cam | `Normal/Event/Parking/RO` folders, dash-cam file names | As GoPro; counts protected event clips; hands the card to the fake-capacity test. |
| Camera | `DCIM/100XXXXX` | As GoPro (MP4, MOV, AVI, TS videos, JPEG photos). |
| 3D printer (Creality and other Marlin boards) | G-code or firmware `.bin` at the top | Checks FAT32 with 4 KB clusters, card size, every firmware file (must be ARM firmware, not a zip or screen file), keeps only one. |
| Klipper printer (Pi system card, K1 data) | `printer_data/config/printer.cfg` | Checks `printer.cfg` the way Klipper reads it (includes, SAVE_CONFIG block). If broken, puts back the newest backup that checks out (`printer-YYYYMMDD_HHMMSS.cfg`), or the config Klipper last started with from `klippy.log`. |
| Steam Deck game card | `steamapps`, `libraryfolder.vdf` (ext4) | Checks and repairs it on Linux with an `e2fsck` undo file, then opens it read-only so the repair stays undoable. Recovery steps. |

More commands: `gadgets switch | camera [--to FOLDER] | printer | klipper [--root FOLDER] | deck`, and
choose a card with `--device /dev/sdb1` (Linux), `disk4s1` (Mac), `E:` (Windows), `--root /Volumes/CARD` or
`--image card.img`.

**Printer firmware** (only from Creality's download centre, creality.com/pages/download, or wiki.creality.com):
`gadgets printer firmware Downloaded.bin [--sha256 HASH]` checks the file is real main-board firmware, checks the
fingerprint, moves old firmware off the card, copies it with a fresh 8.3 name (boards skip a name they flashed
before) and verifies the copy. Then: printer off, insert, power on, wait. K1 / K1C / K1 Max / Ender-3 V3 KE take
the `.img` on a FAT32 USB stick. `gadgets printer format --yes-format` makes FAT32 with 4 KB clusters; the card's
files are copied off first and back afterwards (Windows can't do this on cards over 32 GB).

**Steam Deck recovery**: `gadgets deck image steamdeck-repair-....img.bz2` checks a downloaded recovery image is
complete (the bz2 checks itself) and is a real disk image. Get it only from Valve's Steam Deck Recovery Instructions
(help.steampowered.com/en/faqs/view/1B71-EDF2-EB6D-2BB3); hold Volume Down + Power for the Boot Manager.
"Reinstall SteamOS" keeps games and data; "Re-image" erases everything.

## Hardware workarounds (`gadgets hw`)

| Command | What it does |
|---|---|
| `hw` | Looks at everything below; changes nothing unless `MODE=auto` |
| `hw display` | Black screen / flicker. Mac: panics in graphics code, WindowServer crashes, graphics switching, NVRAM/SMC steps (Intel). Linux: Intel/AMD/nouveau/NVIDIA errors in the kernel log; with Intel panel-self-refresh errors, `auto` adds `i915.enable_psr=0`. Windows: driver-reset events (4101), hang reports, older driver to roll back, TDR delay. |
| `hw display-fix X` | Linux: `psr`, `dc`, `amd-psr`, `amd-sg`, `nomodeset` (never automatic). Mac with two graphics chips: `integrated`, `auto`. Windows: `tdr`. Linux edits GRUB (or the Pi's `cmdline.txt`, or `grubby` on Fedora), backed up first, rebuilt, checked. |
| `hw ram` / `hw ram-fence 0x...` | Memory errors the hardware reported; MemTest86+ is on the stick's boot menu. Fence off failing 1 MB areas: Linux `memmap=` (escaped for GRUB), Windows `bcdedit {badmemory}` (added to areas fenced earlier, up to 12). |
| `hw disk` / `hw clone SRC DEST` / `hw repair-copy DEST` | Signs of a failing disk; copy it first (ddrescue with a map file, rerun to continue; plain `dd` if ddrescue is missing), never writing to the original; then repair the copy. Windows: boot the stick's SystemRescue for this. |
| `hw battery`, `hw charge-limit 80`, `hw power-check` | Capacity, cycles, charger. Charge limit on Linux laptops that support it. `power-check` exits 1 when a long repair shouldn't start on battery. |
| `hw heat [SECONDS]` | Logs temperatures to `Reports/heat-*.csv`, throttling, stopped fans, busiest programs (names only). |
| `hw clock` | Dead CMOS battery: clock years off, clock reset at start-up, hardware clock vs system clock. |
| `hw undo [RUN]` | Puts back every change from that run. |

## Limits

- Hardware faults are worked around, not repaired: replace failing memory, disks, batteries and fans.
- Steam Deck / Klipper (ext4) cards can be repaired on Linux only (or by booting the stick); Mac and Windows can't open ext4.
- The FAT/exFAT undo restores the boot area, FATs and folders. If the card is written to after the repair, those
  parts are left alone (undo says so) rather than overwrite newer data.
- Firmware is never downloaded automatically: Creality, GoPro, DJI and Valve publish no stable checksums, so
  Unbrick checks the file you downloaded from the official page instead.
- Windows parts (`hwfix.ps1`, card checks through `chkdsk`) are parse-checked but were not run on a real Windows PC.
- exFAT folder entries that happen to straddle two clusters are not edited (the Switch's own repair handles those);
  the warning says how many.
- Tests, in `ScanAndFix/fixers/gadgets/tests/`: `vm-test.sh` (cards), `vm-hw-test.sh` (hardware) and `vm-adversarial.sh` (locked cards,
  full stick and card, interruptions, undo on the wrong card, odd names, unreadable sectors, every fix twice).
