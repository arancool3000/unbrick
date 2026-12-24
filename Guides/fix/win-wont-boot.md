# Windows won't start or keeps restarting (boot loop)

keywords: computer won't start wont boot boot loop keeps restarting restarting keeps rebooting automatic repair preparing automatic repair stuck pc keeps restarting spinning dots startup no boot device found operating system not found bootmgr is missing inaccessible boot device
os: Windows
tool: grab, reinstall
next: on the broken PC, unplug every USB device except keyboard and mouse and start it again.

## Symptoms
- Loops on 'Preparing Automatic Repair'
- Restarts before reaching the sign-in screen
- Stuck on spinning dots

## Quick checks
- Unplug every USB device except keyboard and mouse, then try again.
- Hold the power button 10 seconds to fully power off, then start.
- Note any error code shown on screen.
- If Windows asks for a BitLocker recovery key, find it at aka.ms/myrecoverykey on your phone before changing anything.

## Fixes (safest first)
1. Get to the recovery menu: interrupt startup 3 times (hold power as the logo appears) to reach the Windows Recovery Environment.
2. Choose Troubleshoot > Advanced options > Startup Repair.
3. If that fails: Advanced options > Uninstall Updates > Uninstall latest quality update.
4. Try System Restore: Advanced options > System Restore, pick a point before the problem.
5. Try Safe Mode: Advanced options > Startup Settings > Restart > press 4.
6. Last resort: Troubleshoot > Reset this PC > Keep my files. Your files stay but your programs are removed, so copy your files off first.

## Unbrick tool
- More tools > Copy my files off
- More tools > Reinstall (keeping your files)
- Can't get in at all? Start the PC from the Unbrick stick and let it check the disk. Then use More tools > Boot doctor. It can't open a disk locked with BitLocker.

## When to stop and get a pro
- Disk not detected in the BIOS/UEFI, or clicking noises. If the files matter and nothing is backed up, stop here and get a professional before trying anything that writes to the disk.
