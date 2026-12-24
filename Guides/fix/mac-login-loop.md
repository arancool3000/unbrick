# Mac returns to the login screen

keywords: mac login loop won't log in returns to login window
os: Mac
tool: diskspace
next: start the Mac in Safe Mode (step 1).

## Symptoms
- Logs in then goes back to the login window

## Quick checks
- Restart it and try once more.

## Fixes (safest first)
1. Start in Safe Mode and log in. Apple silicon: shut down, hold the power button until 'Loading startup options', pick the disk, then hold Shift and click Continue in Safe Mode. Intel: hold Shift as it starts.
2. If that works: free some space if the disk is nearly full, and remove login items in System Settings > General.
3. Reinstall macOS from Recovery (keeps your files). Apple silicon: shut down, hold the power button until 'Loading startup options', then Options. Intel: hold Cmd+R as it starts.

## Unbrick tool
- More tools > Disk space doctor
- These only help if the Mac still starts. The stick can't repair macOS from outside: use macOS Recovery as above.

## When to stop and get a pro
- Forgotten password: only the owner can reset it. See the 'Forgot a password' guide.
