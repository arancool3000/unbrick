# No internet after reinstalling Windows (no network driver)

keywords: no internet after reinstall fresh install no wifi driver no ethernet driver network adapter missing no network adapters other devices ethernet controller network controller code 28 can't get online to download drivers
os: Windows
tool: netdrivers, drivers

## Symptoms
- Fresh Windows shows no Wi-Fi networks at all
- Device Manager has 'Network controller' or 'Ethernet controller' under Other devices with a yellow mark

## Quick checks
- Is Wi-Fi switched off by a key with an aerial symbol, or in the BIOS?

## Fixes (safest first)
1. Quickest: borrow a phone's internet. Android: plug it in by USB, then Settings > Network & internet > Hotspot & tethering > USB tethering. (An iPhone needs Apple's driver first, so use an Android phone or a USB Ethernet adapter.)
2. Now online? Settings > Windows Update > Advanced options > Optional updates installs the missing driver, or run 'Missing drivers' in Unbrick.
3. No phone? Run 'No internet after reinstall' in Unbrick: Check names the network chip.
4. On another computer, download the driver for that chip from the PC maker's support page, copy its folder to Tools/netdrivers on the stick, then press Fix.
5. Doing this often? python3 ScanAndFix/netdrivers-fetch.py on a computer with internet puts the common drivers on the stick, so Fix works without any of this.

## Unbrick tool
- More tools > No internet after reinstall (Windows only)
- More tools > Missing drivers

## When to stop and get a pro
- The adapter doesn't appear in Device Manager at all, even under Other devices: it may be switched off in the BIOS or faulty.
