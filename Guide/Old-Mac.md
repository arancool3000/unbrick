# Unbrick on an old Intel Mac (2013 MacBook Air / MacBook Pro)

How to test Unbrick on a 2013-era Intel MacBook in two ways: **running the app in macOS**, and **booting the stick**
instead of macOS. A last section shows how to drive the scan over SSH from another Mac on the same Wi-Fi.

## Which macOS your Mac can run

Apple menu > About This Mac shows the model and the macOS version.

| Model | Newest macOS from Apple |
|---|---|
| MacBook Air (Mid 2013, Early 2014) | macOS 11 Big Sur |
| MacBook Pro (Late 2013, Mid 2014) | macOS 11 Big Sur |
| MacBook Pro (Early 2013, Mid 2012 Retina) | macOS 10.15 Catalina |

Unbrick for Intel Macs is built to run on **10.15 Catalina and 11 Big Sur**. Install every update Apple offers
first (Apple menu > System Preferences > Software Update). The Unbrick window uses the Mac's own Safari engine, and
the last Catalina and Big Sur updates bring it up to Safari 15 and 16. Older engines can draw the window badly.

These Macs have no T2 chip and no Secure Boot, so there is nothing to switch off before booting from the stick.

## Part 1: run Unbrick inside macOS

1. Plug the stick into one of the Mac's USB ports directly, not through a hub. It appears on the desktop as
   **Unbrick**. Catalina and Big Sur can read and write it.
2. Open **Unbrick (Intel Mac).app** at the top of the stick (on a phone-made stick, open **Unbrick-mac-intel.zip** first and
   run the app it unpacks). (The plain **Unbrick.app** is for Apple silicon Macs and
   won't open on Intel.) The app isn't signed by Apple yet, so the first time, **right-click it and choose Open**, then
   Open again.
3. Type the Mac's password when asked. The 10-second countdown starts. Click **Let me choose** and pick
   **Scan only** for the first test, so nothing is changed.

No Intel app on the stick yet? It comes from the `Unbrick-Mac-Intel` build (`.github/workflows/app.yml`), released
as `Unbrick-mac-intel.zip`. Unzip it onto the top of the stick. Until then, double-click
`ScanAndFix/Start Here (Mac).command`. On a Mac without Apple's developer tools it opens the text menu, which needs
nothing installed.

If the app won't start from the stick, unzip `Unbrick-mac-intel.zip` on the Mac's desktop and start it from
Terminal, pointing it at the stick:

```bash
UNBRICK_STICK=/Volumes/Unbrick ~/Desktop/"Unbrick (Intel Mac).app"/Contents/MacOS/Unbrick
```

### What to look for

| Check | Expected on 10.15 / 11 |
|---|---|
| The app opens a window, not a browser tab | Window with the Unbrick logo. A browser tab means the window part could not load; note it. |
| Password dialog | The Mac's own dialog, "Unbrick needs your password..." |
| Scan only finishes | All steps, [1/6] to [6/6], then "Done. Report saved to..." |
| File system check | "OK". If not, the advice says **Command-R** (Intel), not the power button. |
| Battery line | A percentage, e.g. "battery: 78% of its original capacity". Older macOS doesn't report it, so Unbrick works it out from the battery itself. A "?" here is a bug. |
| Hardware test line | "hold D at startup", plus the NVRAM / SMC tip for Intel Macs |
| Virus scan | "nothing found" or FOUND lines: the scanner ran. On 10.15 and 11 it is the stick's `Tools/Mac/clamav-legacy` copy (below). If the stick has no such copy you get exactly "NOTE: virus scan skipped. The virus scanner on this stick needs a newer macOS...". "WARNING: the virus scan stopped before it finished" or "...doesn't work on this Mac" means the scanner started and then quit: save the report. |
| Report | A new `.txt` file in the stick's `Reports/` folder |
| Anywhere in the output | No "Traceback", "dyld:", "Abort trap" or "command not found". Any of those is a bug: save the report. |

About the virus scanner: the Mac copy in `Tools/Mac/clamav` is built for macOS 14.8 and newer, and no official ClamAV
Mac release runs on 10.15 (checked December 2026: the oldest ones need 11.3 and have known holes in their file
readers, the current ones need 14.5 or newer). So the stick carries a second copy for Intel Macs,
`Tools/Mac/clamav-legacy`: the current ClamAV release, built from Cisco Talos' signed source code for macOS 10.15 and
newer by `.github/workflows/clamav-legacy.yml`, with everything it needs inside. The scan tries the newer copy first
and uses this one when the Mac is too old for it, so nothing needs installing.

It reaches the stick as `clamav-legacy-macos-x86_64.tar.gz`: `build.sh` downloads it from the Unbrick release and the
stick zip (`app.yml`) takes it from the newest build. Both check that every file in it runs on 10.15 from wherever
the stick is mounted before they use it (`.github/scripts/mac-clamav-legacy.sh`). To add it to a stick by hand,
download that file from the newest run of the "Virus scanner for older Intel Macs" workflow (Actions tab) and unpack
it into the stick's `Tools/Mac` folder, so that `Tools/Mac/clamav-legacy/bin/clamscan` exists.

Check it on the old Mac from Terminal (it prints the ClamAV version and the date of the stick's virus definitions):

```bash
/Volumes/Unbrick/Tools/Mac/clamav-legacy/bin/clamscan --database=/Volumes/Unbrick/Tools/clamav-db --version
```

If the stick has no `clamav-legacy` folder, the scan prints the plain NOTE line above. Other ways to scan:

- Install ClamAV with [MacPorts](https://www.macports.org) (`sudo port install clamav`). MacPorts still supports
  10.15 and 11; Homebrew no longer does. Unbrick uses an installed scanner automatically, but only one that belongs
  to the system (MacPorts' does). A Homebrew copy belongs to your user account, and malware running as you could
  have replaced it, so Unbrick, running with your password, won't start it.
- Or put the old Mac in **Target Disk Mode** (hold **T** at startup) and connect it to a newer Mac by Thunderbolt
  (an Apple Thunderbolt 3 to Thunderbolt 2 adapter on USB-C Macs). Its disk appears on the newer Mac (type the old
  Mac's password if FileVault is on). Unbrick's own scan only checks the Mac it runs on, so scan the old disk from
  Terminal on the newer Mac, with the stick plugged into it too:

  ```bash
  /Volumes/Unbrick/Tools/Mac/clamav/bin/clamscan --database=/Volumes/Unbrick/Tools/clamav-db -r -i \
    "/Volumes/Macintosh HD - Data/Users" "/Volumes/Macintosh HD - Data/Library" "/Volumes/Macintosh HD - Data/Applications"
  ```

  It lists infected files and changes nothing. (`ls /Volumes` shows the old disk's name if it isn't
  "Macintosh HD - Data".)

### Keys for Intel Macs

| Do this | How |
|---|---|
| Recovery (Disk Utility First Aid, reinstall macOS keeping files) | Restart holding **Command-R** |
| Internet Recovery (if the disk's Recovery is broken) | Restart holding **Option-Command-R** |
| Apple Diagnostics (hardware test) | Shut down, then hold **D** while pressing power |
| Reset NVRAM (wrong startup disk, sound, screen, time) | Press power, then hold **Option-Command-P-R** for about 20 seconds (until the second startup chime) |
| Reset SMC (won't charge, fans loud, won't wake, odd power) | Shut down, charger plugged in. Hold **left Shift + left Control + left Option + power** for 10 seconds, release all, press power. |
| Startup Manager (boot the stick) | Press power, then hold **Option** |

## Part 2: boot the stick instead of macOS

This tests the stick's boot menu (Ventoy) on Mac firmware. These Macs start Ventoy's 64-bit UEFI loader from the
Startup Manager, but reports from older Intel Macs are mixed (some show no USB entry at all), so this test is
worth doing.

1. Shut the Mac down. Plug the stick directly into a USB port.
2. Press power and **immediately hold Option** until the disk icons appear (a few seconds). If a firmware password is
   set, type it first.
3. Choose the orange USB icon labelled **EFI Boot** (arrow keys and Return, or click it). That is Ventoy's small boot
   partition. A second USB entry, often labelled **Windows**, is the stick's data partition. Try **EFI Boot** first.
4. The Ventoy menu appears. On a Retina screen it can be small. Pick an entry with the arrow keys and press Return:
   - **SystemRescue**: Linux rescue system. Choose the default entry. If the screen stays black, restart, highlight
     the default entry in SystemRescue's own menu, press **e** and add `nomodeset` to the line starting `linux`.
   - **MemTest86+**: RAM test. RAM on these Macs is soldered in, so this is the only way to test it.
   - **Hiren's BootCD PE**: Windows rescue desktop. The built-in keyboard and trackpad usually work. Wi-Fi does not.
   - **Rescuezilla**: disk imaging, e.g. copy the whole internal SSD to an external drive before risky repairs.
   - If a choice hangs, restart, choose it again and pick **Boot in grub2 mode** in Ventoy's second menu.
5. To get back to macOS, shut down and unplug the stick (or hold Option and choose Macintosh HD).

**No "EFI Boot" in the Startup Manager?** Wait 10 to 20 seconds, since USB is scanned slowly. Unplug and replug the
stick while the menu is showing, or try the other port. If it still doesn't appear, rebuild the stick with the GPT
partition style: `sudo GPT=1 ./build.sh 16 /dev/sdX` (Linux).

### Wi-Fi in the rescue systems: expect none

The 2013-2014 MacBook Air and Late 2013 MacBook Pro use a Broadcom BCM4360 Wi-Fi chip. On Linux it needs Broadcom's
own `wl` driver, and SystemRescue doesn't include it (it isn't in SystemRescue's package list). Earlier models use a
BCM4331, which needs firmware SystemRescue doesn't carry either. To get online from SystemRescue, use one of these:

- an **Apple Thunderbolt to Gigabit Ethernet** adapter. Plug it in **before** pressing power, because these Macs
  may not notice a Thunderbolt adapter plugged in later;
- any **USB Ethernet** adapter;
- a phone's **USB tethering** (Android: Settings > Hotspot > USB tethering; iPhone: Personal Hotspot over USB).

SystemRescue connects by itself once a cable or tethered phone is attached. Run `nmtui` to check.

### What the booted stick can and can't do on a Mac

SystemRescue can't read the Mac's APFS disk, so the Linux "Scan and Fix" doesn't check macOS from there. It is for:

- **Disk health**: `smartctl -a /dev/sda` (the internal SSD). Look for "PASSED" and for the reallocated and
  wear-levelling counts.
- **Rescuing deleted files**: PhotoRec (`photorec`) reads the raw disk and saves what it finds to the stick.
- **RAM**: MemTest86+, from the Ventoy menu.
- **Proving the stick boots** on Mac firmware, keyboard, screen and (with an adapter) network.

To repair macOS itself, use the app (Part 1) or macOS Recovery (Command-R).

## Part 3: drive the scan over SSH from another Mac

Useful when the old Mac's screen or keyboard is unreliable, or to watch the scan from your main Mac. Both Macs must
be on the same Wi-Fi.

### On the old Mac (once)

1. Apple menu > System Preferences > **Sharing**. Tick **Remote Login**. Set "Allow access for" to
   **Only these users: Administrators**.
2. Note the line it shows, "To log in to this computer remotely, type **ssh name@computer-name.local**".
3. So the scan can read every folder over SSH: System Preferences > **Security & Privacy** > Privacy >
   **Full Disk Access**. Click the lock, click **+**, press **Command-Shift-G**, type
   `/usr/libexec/sshd-keygen-wrapper` and click Open. (Newer macOS has an "Allow full disk access for remote
   users" box under Remote Login instead.) Without this, the virus scan can't read Mail, Messages or Safari folders.
4. Stop it sleeping during the test: System Preferences > Energy Saver (Battery on Big Sur) > **Prevent computer
   from sleeping automatically when the display is off**, with the charger connected. Or prefix the scan command
   below with `caffeinate -i`.
5. Plug the stick in. It mounts at `/Volumes/Unbrick`.

### From the other Mac

```bash
ssh -t name@computer-name.local          # the address from step 2; answer "yes" the first time
ls /Volumes                              # the stick should be listed as Unbrick
caffeinate -i sudo env MODE=scan bash "/Volumes/Unbrick/ScanAndFix/Mac - Scan and Fix.command"   # scan only, changes nothing
```

The scan prints the same lines as the app. At the end, press Return to close.

- Fix safe things automatically: the same command with `MODE=auto`.
- Answer each question yourself: `sudo bash "/Volumes/Unbrick/ScanAndFix/menu.sh"` (keep the `-t` on `ssh`).
- Copy the reports to the Mac you're sitting at (run this there, not in the SSH session):

  ```bash
  scp "name@computer-name.local:/Volumes/Unbrick/Reports/*.txt" ~/Desktop/
  ```

When you're done, untick Remote Login again in Sharing, and in Full Disk Access select `sshd-keygen-wrapper` and click **-**, so no remote login can read every file later.

`.local` names not found? Use the old Mac's IP address instead: System Preferences > Network > Wi-Fi shows it.

## Reporting what you found

For each part, note the Mac model, macOS version, what happened and the report file name. Report file names start
with the computer's name, so rename them before you share one. A screenshot of About This Mac or System Information
shows the serial number, so crop it out.
