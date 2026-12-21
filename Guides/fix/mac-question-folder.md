# Mac shows a flashing question-mark folder

keywords: question mark folder flashing folder no startup disk mac can't find system prohibited sign circle slash
os: Mac
tool: bootdoctor (Boot doctor), diskhealth

## Symptoms
- Flashing folder with a question mark at startup
- Circle with a line through it

## Quick checks
- Wait a minute; sometimes it finds the disk.
- Unplug accessories.

## Fixes (safest first)
1. Enter macOS Recovery and use Apple menu > Startup Disk to pick your disk.
2. Run Disk Utility > First Aid on the internal disk.
3. If the disk appears, choose Reinstall macOS from Recovery (keeps files).
4. If the internal disk does not appear at all, the drive or (on older MacBooks) its cable may have failed.

## Unbrick tool
Run: bootdoctor (Boot doctor), diskhealth

## When to stop and get a pro
- Internal disk missing in Disk Utility. If the files matter and nothing is backed up, stop here and get a professional before trying anything that writes to the disk.
- Always back up important files before bigger fixes.
