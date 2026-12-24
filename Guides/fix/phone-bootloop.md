# Android phone stuck restarting or stuck on the logo

keywords: boot loop bootloop android phone keeps restarting stuck on logo samsung pixel oneplus xiaomi motorola won't start won't turn on
os: Android (from Windows, Mac or Linux)
tool: bootloop, phonereviver, outbreak
next: force the phone to restart (step 1 has the buttons for each maker).

## Symptoms
- The maker's logo shows, then the phone restarts, over and over
- Stuck on the logo or the Android animation
- Started right after an update

## Quick checks
- Take out the SD card and unplug everything. Let a hot phone cool down.
- Gets hot while it's off? Stop: that is a battery or board fault, for a repair shop.

## Fixes (least data lost first; stop when it works)
1. **Force restart.** Samsung: Volume Down + Power for 10 seconds. Pixel: Power for 30 seconds. OnePlus: Power + Volume Up for 10 seconds. Xiaomi: Power for 15 seconds. Motorola: Power for 20 seconds.
2. **Safe mode** (starts without the apps you added). Hold Volume Down while the logo shows. If it stays on, copy your photos off now, then remove the newest apps in Settings > Apps.
3. **Clear temporary files** from recovery mode: choose "Wipe cache partition", not "Wipe data". Pixels and many newer phones don't have it. To open recovery mode, start with the phone off:
   - Samsung: USB cable plugged into a computer, then Volume Up + Power (older ones: + Home or Bixby).
   - Pixel, Motorola: Volume Down + Power, then choose Recovery mode. At "No command" hold Power and tap Volume Up.
   - OnePlus: Volume Down + Power. Xiaomi: Volume Up + Power.
4. **Copy your photos off**, if the phone still answers: plug it in and press Back up in Phone boot-loop rescue.
5. **Put the maker's own software back.**
   - Pixel, keeping your data: recovery > "Apply update from ADB", with Google's full update for your model (developers.google.com/android/ota). For the steps: More tools > Phone reviver.
   - Samsung: on a computer, Smart Switch > More > Emergency software recovery. Or a Samsung service centre.
   - Motorola: its Rescue and Smart Assistant program. OnePlus, Xiaomi: a service centre is safest.
6. **Factory reset, last of all.** Recovery > "Wipe data/factory reset" erases everything. Afterwards the phone asks for the Google account that was on it, so check first that you know its password.

## Unbrick tool
- More tools > Phone boot-loop rescue
- More tools > Phone reviver
- More tools > Outbreak fixes: some updates broke many phones at once
- They can only talk to a phone that still answers over USB. Copying photos off needs USB debugging to have been switched on before it broke.
- Unbrick never unlocks a phone or gets round its Google or Samsung account.

## When to stop and get a pro
- Nothing above works, or it shows no logo at all: probably a fault in the phone itself. If it began right after an official update, ask the maker for a free repair.
