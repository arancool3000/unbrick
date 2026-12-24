# Mac shows a flashing question-mark folder

keywords: question mark folder flashing folder no startup disk mac can't find system prohibited sign circle slash
os: Mac
tool: diskhealth
next: unplug everything from the Mac and wait a minute. Still there? Start with step 1.

## Symptoms
- Flashing folder with a question mark at startup
- Circle with a line through it

## Quick checks
- Unplug accessories and wait a minute; sometimes it finds the disk.

## Fixes (safest first)
1. Open macOS Recovery and use Apple menu > Startup Disk to pick your disk. Apple silicon: shut down, hold the power button until 'Loading startup options', then Options. Intel: hold Cmd+R as it starts.
2. Still in Recovery: Disk Utility > First Aid on the internal disk.
3. If the disk is there, choose Reinstall macOS (keeps your files).
4. If the disk isn't listed at all, it or (on older MacBooks) its cable may have failed.

## Unbrick tool
- More tools > Disk health
- These only help if the Mac still starts. The stick can't repair macOS from outside: use macOS Recovery as above.

## When to stop and get a pro
- Internal disk missing in Disk Utility. If the files matter and nothing is backed up, stop here and get a professional before trying anything that writes to the disk.
