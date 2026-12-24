# Paper printer: "my printer won't print"

For home and office inkjet and laser printers. (3D printers: see [Printers.md](Printers.md).)

Open Unbrick, go to **More tools**, and pick **Printer doctor (paper)**. Or run `ScanAndFix/paperprinter.py` (`MODE=auto` to fix).

- **Check** only explains. It changes nothing.
- **Fix** makes the safe repairs, tests the whole chain again, then prints one test page.
- **Undo** puts back a printer that Fix re-added.

## What it checks, in order

| Step | Question | How it works |
|---|---|---|
| 1 Known | Is the printer set up on this computer? Is there a default printer? | Lists the print queues (`lpstat` on Mac/Linux, `Get-Printer` on Windows). |
| 2 Reach | Can the computer reach it? | USB: is it in the USB device list? Network: does its address answer on port 631 (IPP), 9100 or 80? It also listens for printers announcing themselves (Bonjour/mDNS). |
| 3 Printer | What does the printer say? | It asks the printer over IPP. Printers report paper out, jams, open doors, and ink or toner levels. |
| 4 Queue | Is the queue paused or stuck? | A queue pauses after an error and stays paused until someone resumes it. One stuck job also blocks every job behind it. |
| 5 Driver | Driverless or the maker's driver? | Driverless printing (IPP Everywhere / AirPrint) uses the printer's own standard language, so no extra software can break. |
| 6 Test page | Does a page actually come out? | Fix only. It prints one page and checks that the page leaves the queue. |

## The classic cause: the printer changed its address

The router gives the printer a number (an IP address). After a power cut or a router restart, the printer can get a different number. The computer keeps sending pages to the old one. The doctor notices that nothing answers at the old address. It then finds the same printer announcing itself at the new address. **Fix** re-adds the printer at the new address, using driverless printing.

To stop this happening again, open the router's settings page and reserve the printer's address. Routers call this "DHCP reservation" or "static lease".

## What Fix does (and how to undo it)

- **Resumes a paused queue** (`cupsenable`/`cupsaccept`, or Resume on Windows).
- **Clears jobs stuck for more than 10 minutes.** First it writes their names to `Reports/paperprinter/cleared-jobs.txt` on the stick, so you can print them again from the app.
- **Restarts the print service** (CUPS, or the Windows Spooler, removing its leftover files).
- **Sets a default printer** if there is none and you have only one printer.
- **Re-adds the printer driverless.** It does this only when the address changed or the maker's driver is what's failing, and only when it is sure which printer is yours. The old queue is saved first (address, driver, PPD file) in `Reports/paperprinter/`, and **Undo** puts it back.

## What the printer's messages mean

| Printer says | Do this |
|---|---|
| media-empty / media-needed | Load paper in the tray it uses (check the size). |
| media-jam | Open the doors the screen shows. Pull the sheet gently, in the direction it travels. |
| door-open / cover-open | Close it until it clicks. |
| toner-low / marker-supply-low | Order a cartridge. Printing still works. |
| toner-empty / marker-supply-empty | Replace the cartridge. |
| marker-waste-full | Replace the waste ink/toner box. Many printers refuse to print until you do. |
| offline | Switch the printer off and on, then check its screen. |

The doctor can't fix things at the printer itself. It tells you exactly what to do there.
