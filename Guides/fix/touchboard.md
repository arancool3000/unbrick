# Smart touch board / interactive panel not working

keywords: smart board touch board interactive whiteboard interactive panel promethean activpanel activboard benq viewsonic clevertouch newline boxlight touch not working touch offset wrong place ghost touches pen not working no picture frozen panel android classroom
os: Both
tool: touchboard

## Symptoms
- The picture shows but touching the board does nothing
- Touch lands in the wrong place, or on the laptop screen instead of the board
- The board "touches itself" (ghost touches, random clicks)
- No picture / "No signal"
- Pens or the eraser do nothing, or draw the wrong colour
- The panel's built-in Android is frozen or very slow

## Quick checks
- Two cables are needed when a computer drives the panel: HDMI (picture) AND USB (touch). They must go into the SAME numbered input (e.g. HDMI 2 and Touch 2).
- Press the panel's Input/Source button and pick the input the computer is in.
- Turn the panel fully off at the back switch (or the wall) for 30 seconds, then on again.
- Wipe the screen edge and frame: dust, a magnet, a cup or a sticker on the frame causes ghost touches on infrared panels.

## Fixes (safest first)
1. No touch: run Unbrick's Smart touch board doctor. If it says "picture connected but touch is not", the USB touch cable is missing, loose or too long (over 5 m needs an active USB extension). Try another USB port on the computer.
2. Touch in the wrong place or on the wrong screen (Windows): Control Panel > Tablet PC Settings > Setup > Touch input, then touch the board when it turns white (press Enter on the other screens). Then "Calibrate". Undo: "Reset" on the same page.
3. Touch in the wrong place (Mac or the maker's software): use the maker's "Orient" / "Calibrate" in SMART Settings, ActivManager (Promethean) or the panel's own settings menu. Mirroring the displays also stops the touch going to the laptop screen.
4. Ghost touches: clean the frame, remove anything touching the edge, keep strong sunlight or spotlights off the frame, unplug other USB gadgets from the panel, and update the panel's firmware.
5. Pens not working: SMART and older Promethean boards need the maker's driver (SMART Product Drivers, ActivDriver). Check the pen tray/pen batteries; on passive-pen panels the pen's thick and thin ends are recognised by size, so press flat.
6. No picture: see the "Projector / No signal" guide: Source button, cable, adapter, resolution 1920 x 1080 at 60 Hz.
7. Frozen built-in Android: hold the power button until it turns off (or use the back switch), wait 30 seconds. If one app keeps freezing, clear its cache: Settings > Apps > (app) > Storage > Clear cache. With adb set up, Unbrick's "Android" button can list apps, clear caches and restart it.
8. Firmware: update only with the maker's own method: the panel's Settings > System/About > System update (over the network), or the maker's update file on a USB stick as their support page says. Never turn it off during an update.
9. Factory reset (last resort, removes accounts and apps): usually in the panel's Settings > System > Reset / Restore factory settings. The exact menu differs per brand and model (SMART, Promethean, BenQ, ViewSonic, Clevertouch, Newline): see the maker's manual. Schools often lock this with an admin password from IT.

## Unbrick tool
- More tools > Smart touch board doctor. It hasn't been tried on a real board yet.

## When to stop and get a pro
- Cracked glass, a burning smell, lines across the picture, or a panel that will not power on at all.
- Panels under warranty or school-managed: contact the IT team or the maker's support first.
