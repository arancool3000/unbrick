# Computer turns off or restarts randomly

keywords: turns off randomly shuts down randomly restarts randomly power cuts out sudden shutdown
os: Both
tool: hwdetective, explain

## Symptoms
- Turns off without warning

## Quick checks
- Check for overheating and try another charger.

## Fixes (safest first)
1. Windows: Event Viewer > Windows Logs > System, look for Kernel-Power 41 and the events just before.
2. Check temperatures and clean the vents.
3. Test memory: Windows Memory Diagnostic; Mac Apple Diagnostics (Apple silicon: hold power, then Cmd+D at startup options; Intel: hold D at startup).

## Unbrick tool
- More tools > Hardware detective
- More tools > Explain what went wrong

## When to stop and get a pro
- Power supply or battery failure suspected.
- Always back up important files before bigger fixes.
