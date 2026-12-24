# Windows Update stuck or failing

keywords: windows update stuck failed update failed update error 0x8 update loop undoing changes working on updates pending restart
os: Windows
tool: apps, reinstall

## Symptoms
- Stuck at a percentage
- 'We couldn't complete the updates. Undoing changes'
- Error codes starting 0x8

## Quick checks
- Wait: big updates can take an hour. If the disk light blinks it's still working.
- Check free space (aim for 20 GB free).

## Fixes (safest first)
Copy anything you can't lose to another drive before the bigger steps.

1. Restart and try again.
2. Settings > System > Troubleshoot > Other troubleshooters > Windows Update.
3. Run DISM /Online /Cleanup-Image /RestoreHealth, then sfc /scannow in Terminal (Admin).
4. Pause updates, restart, then resume.
5. Settings > System > Recovery > 'Fix problems using Windows Update' reinstalls the current version keeping files and apps.

## Unbrick tool
- More tools > Everyday fixes
- More tools > Reinstall (keeping your files)

## When to stop and get a pro
- Update loop stops it booting: see the 'Windows won't start' guide.
