# Mac stuck on Apple logo or progress bar

keywords: stuck apple logo progress bar loading bar won't start mac frozen at startup boot loop mac restarting
os: Mac
tool: reinstall

## Symptoms
- Apple logo with a bar that never finishes
- Mac restarts over and over

## Quick checks
- Unplug all accessories and wait 20 minutes (updates can be slow).
- A nearly full disk is a common cause.

## Fixes (safest first)
1. Force restart: hold the power button 10 seconds, then start again.
2. Try Safe Mode (keys in the 'Mac is slow' guide).
3. Enter macOS Recovery (Apple silicon: hold power until 'Loading startup options' > Options; Intel: Cmd+R at startup) and run Disk Utility > First Aid on the startup volume.
4. From Recovery choose Reinstall macOS: it keeps your files and apps.
5. Intel Macs only: reset NVRAM (Option+Cmd+P+R for 20 seconds).

## Unbrick tool
- More tools > Reinstall (keeping your files)
- These only help if the Mac still starts. The stick can't repair macOS from outside: use macOS Recovery as above.

## When to stop and get a pro
- First Aid fails, or the disk is missing in Disk Utility. If the files matter and nothing is backed up, stop here and get a professional before trying anything that writes to the disk.
- Always back up important files before bigger fixes.
