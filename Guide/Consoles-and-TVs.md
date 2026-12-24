# Consoles and TVs

Run **More tools > Consoles and TVs** (or `MODE=scan python3 ScanAndFix/consoles.py`). It never downloads firmware: get the file from the maker's own page, leave it in Downloads, then press **Check** and **Fix**. (**Console system reinstall** is the tool that downloads the official PlayStation and Xbox files for you.) Neither has been tried on a real console or TV yet.

| Device | Official file | Stick | Where Unbrick puts it |
|---|---|---|---|
| PlayStation 5 | PS5UPDATE.PUP (playstation.com) | FAT32 or exFAT, MBR | `PS5/UPDATE/PS5UPDATE.PUP` |
| PlayStation 4 | PS4UPDATE.PUP | FAT32 or exFAT, MBR | `PS4/UPDATE/PS4UPDATE.PUP` |
| Xbox One / Series | OSU1.zip (support.xbox.com) | NTFS, 8 GB+ | `$SystemUpdate/` at the top |
| Samsung TV | T-xxxx zip (samsung.com) | FAT32 | `T-xxxx/` folder at the top |
| LG TV | .epk in a zip (lg.com) | FAT32 | `LG_DTV/` |
| Sony Android/Google TV | file from sony.com | FAT32 | top of the stick |
| Switch, Fire TV, Chromecast, Roku | none (they update online) | - | steps only |

What it checks: the name (it also accepts browser copies like `PS5UPDATE (1).PUP` and renames them), the size, PlayStation file header, the zip's contents, the stick's file system and partition table, the 4 GB FAT32 limit and free space.

- **Fix** copies the file and reads it back. Anything already in that spot is moved to `Quarantine/consoles/` first. **Undo** puts it back.
- Formatting erases the stick, so the app never does it on its own. If the stick is empty and in the wrong format, run `MODE=auto python3 ScanAndFix/consoles.py --device ps5 --format --yes-format`. It refuses if the stick has files on it. A Mac can't make NTFS; for Xbox, format on Windows or Linux.

## On the device (gentlest first)
- **PS5 / PS4 Safe Mode:** turn fully off, hold power until the **second beep**, connect the controller by cable. Restart, then Clear Cache (PS5), then Rebuild Database, then Update from USB. Reinstall erases everything and needs the larger *reinstallation* file.
- **Xbox Startup Troubleshooter:** unplug for 30 s, hold **Pair + Eject** (Pair only without a disc drive) and press Xbox for 10-15 s until the second tone. Then choose Offline System Update. "Reset, keep games and apps" fixes most start-up trouble.
- **Switch:** hold power 12 s to restart. Maintenance Mode: Volume Up + Down + Power. microSD errors: use the **Gadget memory cards** tool.
- **Fire TV:** Select + Play for 5 s restarts it. Back + Right for 10 s resets it. **Chromecast:** hold its button about 25 s. **Roku:** use the reset pin, about 20 s.
- **No signal / HDMI-CEC:** pick the right input. Unplug everything for 60 s, then turn the TV on first. Try another port and cable. Turn off CEC (Anynet+, SimpLink, BRAVIA Sync) to test. PlayStation: Safe Mode > Change Video Output. Xbox: hold Xbox + Eject for low-resolution start.

Log: `Reports/consoles.log`.
