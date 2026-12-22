# Bambu Lab printer doctor

For Bambu Lab X1 / X1 Carbon / X1E, P1P / P1S, A1 / A1 mini (H2D and P2S are recognised too).
The doctor reads the printer's status over your home network and explains it. **It never moves or heats the printer.** Tested
against a pretend printer so far, not a real one.

## What you need
- The printer and this computer on the **same Wi-Fi / network** (not a guest network).
- The printer's **access code**: on the printer's screen, *Settings > WLAN* (X1/P1) or *Settings > Network* (A1) shows
  "Access code". Type it into the masked box in Unbrick. Unbrick keeps it in memory for that one check only;
  it is never saved, logged or shown.
- Optional: the printer's IP address (same screen). Without it Unbrick listens for the printer's own "I'm here" broadcast.
- Newer firmware may only allow local access with **LAN mode** (and on some versions **Developer mode**) switched on.
  Turning LAN mode on or off changes the access code: read it again.

## What Check does
1. **find**: listens for the broadcast every Bambu printer sends (UDP 1990/2021) and shows model, serial and firmware.
2. **connect**: logs in to the printer's own encrypted status channel (MQTT over TLS, port 8883, user `bblp`).
   Bambu printers use a certificate they sign themselves; Unbrick accepts it only for this connection, to the
   address you typed or the printer broadcast, and prints its fingerprint.
3. **status**: asks the printer for a full report and its firmware versions (read-only requests).
4. **heaters**: nozzle, bed, chamber vs their targets (0 C while heating = unplugged/broken sensor).
5. **job**: state, progress, fans, microSD card, Wi-Fi strength, the last print error.
6. **AMS**: each unit's humidity level (5 dry ... 1 wet), what is in every slot and how much is left.
7. **errors**: every HMS code in plain English with Bambu's fix and the link to its official page
   `https://wiki.bambulab.com/en/<x1|a1|h2>/troubleshooting/hmscode/<code>` (index: https://wiki.bambulab.com/en/hms/home).

Then it explains the common fixes, the ones matching your errors first: clogged nozzle, bed/nozzle temperature
faults, AMS feed and pull-back failures, first layer / lidar, microSD card, Wi-Fi / LAN-only mode, firmware.

## What Fix adds (only after you press OK on the confirm)
- Reads the status again.
- If the printer's **microSD card** is plugged into this computer: its format (must be FAT32 or exFAT), free space,
  and how much the `timelapse` folder takes.
- If you downloaded **offline firmware from Bambu's own page** (https://bambulab.com/en/support/firmware-download)
  into Downloads, copies it to the card's top folder (unzipped), with its SHA-256 to compare. Files whose name
  doesn't name a Bambu model and a `01.xx.xx.xx` version are refused. Nothing is ever downloaded by Unbrick.
  Then on the printer: *Settings > Firmware* > update from SD. Follow any readme in Bambu's zip; it wins.

## Formatting the microSD card
Copy off anything you want first. Best: on the printer, *Settings > Storage > Format*. On a computer:
Mac Disk Utility > Erase > "MS-DOS (FAT)" for 32 GB and under, "ExFAT" above; Windows: right-click > Format > FAT32/exFAT.

## Command line
```
python3 ScanAndFix/bambudoctor.py scan [--ip 192.168.1.50] [--serial SN]   # asks for the access code
python3 ScanAndFix/bambudoctor.py hms 0300_0100_0001_0007
python3 ScanAndFix/bambudoctor.py card --card /Volumes/PRINTER
python3 ScanAndFix/bambudoctor.py firmware --file ~/Downloads/<official file>.zip --card /Volumes/PRINTER
```
Tests: `python3 tests-bambu/test_bambudoctor.py` (fake TLS printer, no real printer needed).
