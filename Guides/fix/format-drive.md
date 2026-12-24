# USB stick or SD card needs formatting, is write-protected or shows the wrong size

keywords: format usb stick sd card format fat32 exfat ntfs raw needs formatting write protected read only wrong size smaller size fake usb fake capacity camera card nintendo switch car stereo secure erase wipe
os: Both
tool: formatter

## Symptoms
- "You need to format the disk before you can use it" / RAW
- Windows refuses FAT32 for a card over 32 GB
- "The disk is write-protected"
- A 32 GB stick shows as 200 MB or similar
- A cheap huge stick loses files

## Quick checks
- SD cards and adapters have a small lock slider on the side: slide it towards the contacts.
- If it says RAW or "needs formatting", do NOT format yet: get the files off first.

## Fixes (safest first)
1. RAW / needs formatting: run Deep Recovery, or Disk surgeon (Mac and Linux), first; only format once the files are safe.
2. Write-protected: Format & fix drives > "unlock" clears the software read-only flag. If it stays locked, the stick is worn out: copy files off and replace it.
3. Wrong size: "fixsize" makes the full size usable again. It erases everything on the stick.
4. Fake stick: copy your files off it first, because a fake can overwrite them. "fakecheck" then tests the real capacity.
5. Format: exFAT for sharing between Windows and Mac, FAT32 ("camera" preset) for cameras, consoles and car stereos, NTFS for Windows only, APFS for Macs only, ext4 for Linux/Raspberry Pi.

## Unbrick tool
- More tools > Format & fix drives. Plan only shows the commands. The formatting itself is done in a terminal, where you type the disk's name and size: `python3 ScanAndFix/formatter.py`.

## When to stop and get a pro
- The files are precious and the card is not detected at all: a data recovery lab can read the chip.
