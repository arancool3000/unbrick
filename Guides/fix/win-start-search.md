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
1. Run DISM /Online /Cleanup-Image /RestoreHealth, then sfc /scannow.
2. Install updates: Settings > Windows Update.
3. Create a new user to test.

## Unbrick tool
- More tools > Everyday fixes
- More tools > Reinstall (keeping your files)

## When to stop and get a pro
- Still broken after a repair install.
- Always back up important files before bigger fixes.
