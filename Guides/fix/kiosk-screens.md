# Kiosk, signage or TV-display screen gone wrong

keywords: kiosk signage digital signage display screen tv menu board self service pod check in desktop showing windows desktop exposed frozen screen no signal stuck updating windows update black screen touch not working touchscreen
os: Windows
tool: kioskguard, display, drivers

## Symptoms
- The Windows desktop, taskbar or Start menu is showing to the public instead of the kiosk app
- The screen is frozen, or the app says 'Not Responding'
- 'No signal' on the screen or TV
- Stuck on 'Working on updates' or 'Don't turn off your PC'
- Black screen, sometimes with only a mouse pointer
- The touchscreen ignores touches or touches land in the wrong place

## Quick checks
- Desktop showing: the kiosk app crashed or closed. Restart it, then install Kiosk guardian so it comes back by itself behind a 'Restarting...' screen.
- Frozen: wait 1 minute, then press Ctrl+Shift+Esc, pick the app and End task. If even the pointer is frozen, hold the power button for 10 seconds.
- No signal: check the PC is on (lights, fan), then both ends of the HDMI/DisplayPort cable and the TV's input (Source button). Try another cable or TV port.
- Updates: let it finish (up to 1-2 hours). Only if the dots stop for 3 hours, hold the power button.
- Black screen with a pointer: press Ctrl+Alt+Del. If Task Manager opens, File > Run new task > explorer.exe, or start the kiosk app.
- Touch: clean the screen edges (dirt on the bezel acts as a touch), unplug and replug the touch USB cable (a separate cable from HDMI on most screens).

## Fixes (safest first)
1. Install Unbrick > Kiosk guardian with the app's .exe path or web address: it restarts the app within seconds, covers the screen while it does, closes error pop-ups and restarts the PC if the app keeps crashing.
2. Turn on its 'stop interruptions' option so crash dialogs, notifications and update restarts never appear during opening hours, and the nightly restart so updates install at 04:00 instead.
3. Use a separate kiosk account with no admin rights and auto sign-in (Microsoft's Autologon tool) so the screen recovers after a power cut by itself.
4. Touch in the wrong place: search 'Calibrate the screen for pen or touch input' > Setup (pick which screen is the touch one) > Calibrate. Reinstall the touch driver from Device Manager > Human Interface Devices.
5. No signal after a Windows update: the graphics driver may have changed. Boot to Safe mode, roll back the display driver (Device Manager > Display adapters > Properties > Driver > Roll Back).
6. Set the PC's BIOS to 'Power on after power loss' (often under Power or ACPI settings) so it starts by itself after an outage.

## Unbrick tool
- More tools > Kiosk guardian (Windows only)
- More tools > Display doctor
- More tools > Missing drivers

## When to stop and get a pro
- The screen itself shows lines, dark patches or flickers with every source: the panel or its power board is failing.
- The PC won't power on, or beeps: a hardware fault.
- Always back up important files before bigger fixes.
