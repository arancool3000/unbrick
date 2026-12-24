# Mac stuck on Apple logo or progress bar

keywords: stuck apple logo progress bar loading bar won't start mac frozen at startup boot loop mac restarting
os: Mac
tool: reinstall
next: hold the Mac's power button for 10 seconds, then start it again.

## Symptoms
- Apple logo with a bar that never finishes
- Mac restarts over and over

## Quick checks
- Unplug everything except the charger, then wait: after an update the bar can take an hour.

## Fixes (safest first)
1. Force restart: hold the power button for 10 seconds, then start it again.
2. Intel Macs only: start it holding Option+Cmd+P+R for 20 seconds (this resets a few start-up settings, not your files).
3. Start in Safe Mode. Apple silicon: shut down, hold the power button until 'Loading startup options', pick the disk, then hold Shift and click Continue in Safe Mode. Intel: hold Shift as it starts. If that works, free some space: a nearly full disk is a common cause.
4. Open macOS Recovery and run Disk Utility > First Aid on the disk. Apple silicon: shut down, hold the power button until 'Loading startup options', then Options. Intel: hold Cmd+R as it starts.
5. From Recovery choose Reinstall macOS: it keeps your files and apps.

## Unbrick tool
- More tools > Reinstall (keeping your files)
- These only help if the Mac still starts. The stick can't repair macOS from outside: use macOS Recovery as above.

## When to stop and get a pro
- First Aid fails, or the disk is missing in Disk Utility. If the files matter and nothing is backed up, stop here and get a professional before trying anything that writes to the disk.
