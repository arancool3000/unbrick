# Windows won't start or keeps restarting (boot loop)

keywords: won't start wont boot boot loop restarting keeps rebooting automatic repair preparing automatic repair stuck spinning dots startup
os: Windows
tool: bootdoctor (Boot doctor); back up first with grab/backups; reinstall keeps files

## Symptoms
- Loops on 'Preparing Automatic Repair'
- Restarts before reaching the sign-in screen
- Stuck on spinning dots

## Quick checks
- Unplug every USB device except keyboard and mouse, then try again.
- Hold the power button 10 seconds to fully power off, then start.
- Note any error code shown on screen.

## Fixes (safest first)
1. Get to the recovery menu: interrupt startup 3 times (hold power as the logo appears) to reach the Windows Recovery Environment.
2. Choose Troubleshoot > Advanced options > Startup Repair.
3. If that fails: Advanced options > Uninstall Updates > Uninstall latest quality update.
4. Try System Restore: Advanced options > System Restore, pick a point before the problem.
5. Try Safe Mode: Advanced options > Startup Settings > Restart > press 4.
6. Last resort: Troubleshoot > Reset this PC > Keep my files (back up first with Unbrick).

## Unbrick tool
Run: bootdoctor (Boot doctor); back up first with grab/backups; reinstall keeps files

## When to stop and get a pro
- Disk not detected in the BIOS/UEFI, or clicking noises. If the files matter and nothing is backed up, stop here and get a professional before trying anything that writes to the disk.
- Always back up important files before bigger fixes.
