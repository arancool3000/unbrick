# Printer not working

keywords: printer won't print offline print queue stuck paper jam printing error printer not found scanner
os: Both
tool: paperprinter

## Symptoms
- Printer shows Offline
- Jobs stuck in the queue
- Computer can't find the printer

## Quick checks
- Printer on, paper and ink loaded, no error light.
- Printer and computer on the same Wi-Fi (or cable plugged in).
- Turn the printer off and on.

## Fixes (safest first)
1. Windows: Settings > Bluetooth & devices > Printers & scanners > your printer > Open print queue, cancel all jobs.
2. Windows: restart the Print Spooler (run services.msc > Print Spooler > Restart).
3. Mac: System Settings > Printers & Scanners, remove the printer (right-click > Remove) and add it again.
4. Install the maker's current driver, or use the built-in driverless (IPP / AirPrint) option.
5. Give the printer a fixed IP in the router if it keeps going offline.

## Unbrick tool
- More tools > Printer doctor (paper)

## When to stop and get a pro
- Hardware error codes on the printer's own screen.
- Always back up important files before bigger fixes.
