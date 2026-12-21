# No internet after reinstalling Windows (no network driver)

keywords: no internet after reinstall fresh install no wifi driver no ethernet driver network adapter missing no network adapters other devices ethernet controller network controller code 28 can't get online to download drivers
os: Windows
tool: netdrivers (No internet after reinstall), then drivers (Missing drivers)

## Symptoms
- Fresh Windows shows no Wi-Fi networks at all
- Device Manager has 'Network controller' or 'Ethernet controller' under Other devices with a yellow mark
- Settings > Network shows no Wi-Fi or Ethernet section

## Quick checks
- Device Manager (right-click Start): look under Network adapters and Other devices.
- Is Wi-Fi switched off in the BIOS or by a key with an aerial symbol?

## Fixes (safest first)
1. Run Unbrick 'No internet after reinstall' and press Fix: it names the chip (e.g. Intel AX201) and installs the matching driver from the stick, no internet needed.
2. Plan B, Android phone: plug in by USB, then Settings > Network & internet > Hotspot & tethering > USB tethering. Windows has the driver built in.
3. Plan B, iPhone: Personal Hotspot over USB needs Apple's driver; use an Android phone or a USB Ethernet adapter if it doesn't appear.
4. Once online, run 'Missing drivers' or Settings > Windows Update > Advanced options > Optional updates for the rest.
5. Before first boot (or if Windows won't log in): start from the stick, Windows boot menu, press N to add the network drivers to the installed Windows.
6. No match on the stick: on another computer get the driver from the PC maker's support page, copy the folder to the stick's Tools/netdrivers, press Fix again.

## Unbrick tool
Run: netdrivers (No internet after reinstall), then drivers (Missing drivers)

## When to stop and get a pro
- The adapter doesn't appear in Device Manager at all, even under Other devices: it may be switched off in the BIOS or faulty.
- Always back up important files before bigger fixes.
