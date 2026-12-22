# Android phone stuck restarting or stuck on the logo

keywords: boot loop bootloop android phone keeps restarting stuck on logo samsung pixel oneplus xiaomi motorola won't start
os: Android (from Windows, Mac or Linux)
tool: bootloop, phonereviver, outbreak

## Symptoms
- The maker's logo shows, then the phone restarts, over and over
- Stuck on the logo or the Android animation
- Started right after an update (check Outbreak fixes: some updates broke many phones at once)

## Fixes (least data lost first; stop when it works)
1. **Force restart.** Samsung: Volume Down + Power ~10 s. Pixel: hold Power ~30 s. OnePlus: Power + Volume Up ~10 s. Xiaomi: Power ~15 s. Motorola: Power (or Power + Volume Down) 10-20 s. Remove SD card and accessories; let a hot phone cool.
2. **Safe mode** (no downloaded apps). Hold Volume Down while the logo/animation shows. If it stays on, remove the newest apps in Settings > Apps and copy your photos off now.
3. **Wipe cache partition** (temporary files only) from recovery mode. Not on Pixels and many newer phones.
   - Samsung: off, USB cable plugged into a computer, Volume Up + Power (Home models: + Home; Bixby models: + Bixby).
   - Pixel / Motorola: off, Volume Down + Power > 'Recovery mode'. At 'No command' hold Power, tap Volume Up.
   - OnePlus: off, Volume Down + Power. Xiaomi: off, Volume Up + Power.
4. **Back up** what is reachable. If the phone shows up to adb even briefly: `bootloop.py backup` copies DCIM, Pictures, Download, Documents, Movies and Recordings to the stick.
5. **Official reinstall.**
   - Pixel, keeps data: recovery > 'Apply update from ADB', then `adb sideload` Google's full OTA for your model (developers.google.com/android/ota). Unbrick: `phonereviver.py sideload <zip> --confirm SIDELOAD`.
   - Pixel, full: Android Flash Tool (flash.android.com) or the factory image's `flash-all`. flash-all **erases** the phone. Factory images need an unlocked bootloader, and unlocking erases the phone.
   - Samsung: Smart Switch > More > Emergency software recovery, with the phone in Download mode (off, hold Volume Up + Volume Down and plug in the cable; older: Volume Down + Home + Power). Or a Samsung service centre. (Repair shops use Odin; it is not Samsung's consumer tool.)
   - Motorola: Rescue and Smart Assistant. OnePlus / Xiaomi: official full package from the maker, or a service centre.
6. **Factory reset, last.** Recovery > Wipe data/factory reset erases everything. Afterwards the phone asks for the Google account that was on it (Factory Reset Protection). Have the password ready, or recover it first at accounts.google.com/signin/recovery.

## Unbrick tool
- More tools > Phone boot-loop rescue
- More tools > Phone reviver
- More tools > Outbreak fixes
- They can only talk to a phone that still answers over USB. Copying photos off needs USB debugging to have been switched on before it broke.

## What Unbrick never does
Unlock a bootloader, get around Factory Reset Protection or a Google/Samsung account lock, or use factory flashing modes (EDL and similar).

## Get a pro if
Nothing above works, the phone gets hot while off, or it won't show any logo: likely a board fault. If the loop began right after an official update, ask the maker for a free repair.
