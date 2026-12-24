# Start menu or search not working

keywords: start menu not working search not working taskbar unresponsive windows key does nothing
os: Windows
tool: apps, reinstall

## Symptoms
- Start won't open
- Search finds nothing

## Quick checks
- Restart Windows Explorer from Task Manager.

## Fixes (safest first)
Copy anything you can't lose to another drive before the bigger steps.

1. Right-click Start > Terminal (Admin). Run DISM /Online /Cleanup-Image /RestoreHealth, then sfc /scannow.
2. Install updates: Settings > Windows Update.
3. Create a new user to test.

## Unbrick tool
- More tools > Everyday fixes
- More tools > Reinstall (keeping your files)

## When to stop and get a pro
- Still broken after a repair install.
