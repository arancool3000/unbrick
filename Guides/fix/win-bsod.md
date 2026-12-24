# Blue screen (BSOD) on Windows

keywords: blue screen bsod stop code crash sad face your pc ran into a problem critical process died irql memory management whea bad ram faulty memory
os: Windows
tool: explain, drivers, hwdetective

## Symptoms
- 'Your PC ran into a problem and needs to restart'
- A stop code such as CRITICAL_PROCESS_DIED or IRQL_NOT_LESS_OR_EQUAL

## Quick checks
- Write down the stop code and any file name shown (often a .sys driver).
- Did it start after a new device, driver or update?

## Fixes (safest first)
Copy anything you can't lose to another drive before the bigger steps.

1. Unplug new hardware and undo recent driver installs (Device Manager > device > Properties > Driver > Roll Back Driver).
2. Update Windows and drivers: Settings > Windows Update > Advanced options > Optional updates.
3. Check memory: search 'Windows Memory Diagnostic' > Restart now and check for problems.
4. Repair system files: open Terminal (Admin) and run DISM /Online /Cleanup-Image /RestoreHealth, then sfc /scannow.
5. If it can't boot at all, use the 'Windows won't start' guide.

## Unbrick tool
- More tools > Explain what went wrong
- More tools > Missing drivers
- More tools > Hardware detective

## When to stop and get a pro
- Blue screens mention WHEA or hardware errors repeatedly, or the memory test finds errors: likely failing RAM, disk or overheating.
