# Windows Update stuck or failing

keywords: windows update stuck failed error 0x8 update loop undoing changes working on updates pending restart
os: Windows
tool: reinstall (repair install keeps apps and files)

## Symptoms
- Stuck at a percentage
- 'We couldn't complete the updates. Undoing changes'
- Error codes starting 0x8

## Quick checks
- Wait: big updates can take an hour. If the disk light blinks it's still working.
- Check free space (aim for 20 GB free).

## Fixes (safest first)
1. Restart and try again.
2. Settings > System > Troubleshoot > Other troubleshooters > Windows Update.
3. Run sfc /scannow and DISM /Online /Cleanup-Image /RestoreHealth in Terminal (Admin).
4. Pause updates, restart, then resume.
5. Settings > System > Recovery > 'Fix problems using Windows Update' reinstalls the current version keeping files and apps.

## Unbrick tool
Run: reinstall (repair install keeps apps and files)

## When to stop and get a pro
- Update loop stops it booting: see the 'Windows won't start' guide.
- Always back up important files before bigger fixes.
