# TV stuck, boot-looping or needs firmware from USB

keywords: tv boot loop bootloop stuck logo samsung lg sony philips tcl hisense firmware usb update smart tv won't start restarting
os: Both
tool: tvrescue

## Symptoms
- The TV restarts over and over or stays on the logo
- Apps or the menu crash after an update
- The maker asks you to update the firmware from USB

## Quick checks
- Unplug the TV from the wall for 60 seconds (not just standby), then switch it on.
- Find the exact model on the sticker on the back (region letters matter).
- Note any blinking LED pattern; makers use it as an error code.

## Fixes (safest first)
Use only firmware for the exact model and region: the wrong file can stop the TV working for good.

1. If the menu still opens: update over the internet from the TV's Settings > Support/System > Software update.
2. Otherwise run TV firmware rescue: type brand and model; it gives the maker's own firmware page and says which file to pick.
3. Download that file, press Prepare: Samsung gets its T-xxxx folder at the top level, LG an LG_DTV folder with the .epk, Philips autorun.upg at the top level, on a FAT32 stick.
4. Plug the stick into the TV while it is on and accept the update. Don't unplug until it restarts.

## Unbrick tool
- More tools > TV firmware rescue. It hasn't been tried on a real TV yet.

## When to stop and get a pro
- The TV can't open its menu at all. Most makers have no do-it-yourself USB method for that (Philips has one on some models): contact the maker. TCL and Hisense mostly supply firmware only through support.
