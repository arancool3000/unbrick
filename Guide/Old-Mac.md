# Unbrick on an old Intel Mac (2012 to 2015)

Two ways to use it: **run the app in macOS** (start here, it does the most), or **start the Mac from the stick**. Part 3
is for running the check from another Mac on the same Wi-Fi.

Apple menu > About This Mac shows the model and the macOS version.

| Model | Newest macOS from Apple |
|---|---|
| MacBook Air and MacBook Pro (Early or Mid 2015) | macOS 12 Monterey |
| MacBook Air (Mid 2013, Early 2014) | macOS 11 Big Sur |
| MacBook Pro (Late 2013, Mid 2014) | macOS 11 Big Sur |
| MacBook Pro (Early 2013, Mid 2012 Retina) | macOS 10.15 Catalina |

The Intel app is built for **10.15 Catalina and newer**. Install every update Apple offers first (Apple menu > System
Preferences > Software Update): the Unbrick window uses the Mac's own Safari, and old versions can draw it badly.

## Part 1: run Unbrick in macOS

1. Plug the stick straight into the Mac, not through a hub.
2. Open **Unbrick-mac-intel.zip** on the stick, then open the app it unpacks. (On some sticks the app is already there as
   **Unbrick (Intel Mac).app**. **Unbrick-Mac.zip** and **Unbrick.app** are for newer Macs with Apple silicon.)
3. The first time, **right-click the app and choose Open**, then Open again. Apple hasn't signed it yet.
4. Type the Mac's password when asked, then choose **Check only**, so nothing is changed.

No app, or it won't start? Double-click `ScanAndFix/Start Here (Mac).command`. If the Mac has no Python it opens a text
menu, which needs nothing installed.

### What you should see

| Check | On 10.15 and 11 |
|---|---|
| The window | Its own window with the Unbrick logo, not a browser tab |
| Password | The Mac's own dialog |
| The check | Every numbered step, then "Done. Report saved to..." |
| Battery | A percentage, e.g. "78% of its original capacity" |
| Virus scan | It ran, or says "virus scan skipped" and why |
| Anywhere | Never "Traceback", "dyld:", "Abort trap" or "command not found". Any of those is a bug: keep the report |

**The virus scanner:** ClamAV's own Mac version is too new for these Macs, so the stick has a second copy for them in
`Tools/Mac/clamav-legacy`. If your stick hasn't got it, the check says the virus scan was skipped. You can then install
ClamAV with [MacPorts](https://www.macports.org) (`sudo port install clamav`) and Unbrick uses that. It won't use a
Homebrew copy: that belongs to your own account, so malware running as you could have swapped it. Or hold **T** as the
Mac starts (Target Disk Mode) and connect it to a newer Mac by Thunderbolt: its disk shows up there, ready to scan.

### Keys for Intel Macs

| Do this | How |
|---|---|
| Recovery (check the disk, reinstall macOS keeping your files) | Hold **Command-R** as it starts |
| Recovery over the internet, if that one is broken | Hold **Option-Command-R** as it starts |
| Hardware test | Shut down, then hold **D** while pressing power |
| Reset NVRAM (wrong startup disk, sound, screen or time) | Press power, then hold **Option-Command-P-R** for about 20 seconds |
| Reset SMC (won't charge, loud fans, won't wake) | Shut down, charger in. Hold **left Shift + left Control + left Option + power** for 10 seconds, let go, press power |
| Start from the stick | Press power, then hold **Option** |

## Part 2: start the Mac from the stick

This is for a Mac whose macOS won't start. It can check the disk's health and look for deleted files. It **can't repair
macOS**: use Recovery (Command-R) for that. These Macs have no T2 chip and no Secure Boot, so there is nothing to switch
off first. Old Macs vary, and it hasn't been tried on every model.

1. Shut the Mac down. Plug the stick straight into it.
2. Press power and **hold Option at once**, until the disk icons appear. Type the firmware password if there is one.
3. Choose the orange USB icon called **EFI Boot** (arrow keys and Return, or click).
4. Unbrick's menu appears. Choose **macOS Recover**. A stick made with `build.sh` shows a list of rescue systems
   instead: choose **SystemRescue**, or **MemTest86+** to test the memory.
5. To get back to macOS, shut down and unplug the stick.

**No EFI Boot icon?** Wait 20 seconds, then unplug the stick and plug it in again while the icons are showing, or try the
other USB port. Check that the stick is FAT32 and has the **EFI** folder at the top ([Phone.md](Phone.md)). Still
nothing: this Mac may not start from USB sticks made this way, so use Part 1 or Recovery.

**Black screen?** Restart and choose **Screen stays black? Recover in simple screen mode**.

**No Wi-Fi** is normal: these Macs need Broadcom's own Wi-Fi driver, which rescue systems leave out. Use a network cable
with an adapter (plug a Thunderbolt one in before pressing power), or a phone's USB tethering.

## Part 3: run the check from another Mac

Useful when the old Mac's screen or keyboard is broken. Both Macs must be on the same Wi-Fi.

**On the old Mac, once:**

1. System Preferences > **Sharing** > tick **Remote Login**, for **Only these users: Administrators**.
2. Note the line it shows: "To log in to this computer remotely, type **ssh name@computer-name.local**".
3. So the check can read every folder: System Preferences > **Security & Privacy** > Privacy > **Full Disk Access** > lock >
   **+**, press **Command-Shift-G**, type `/usr/libexec/sshd-keygen-wrapper` and click Open.
4. Plug in the charger and the stick.

**On the other Mac, in Terminal:**

```bash
ssh -t name@computer-name.local          # the line from step 2; answer "yes" the first time
ls /Volumes                              # the stick's name; use it below if it isn't Unbrick
caffeinate -i sudo env MODE=scan bash "/Volumes/Unbrick/ScanAndFix/Mac - Scan and Fix.command"   # changes nothing
```

`MODE=auto` instead of `MODE=scan` makes the safe repairs. To copy the reports to the Mac you're sitting at (run this
there):

```bash
scp "name@computer-name.local:/Volumes/Unbrick/Reports/*.txt" ~/Desktop/
```

**When you're done,** untick Remote Login, and take `sshd-keygen-wrapper` out of Full Disk Access again, so nobody can
read your files from another computer later.

`.local` name not found? Use the old Mac's IP address: System Preferences > Network > Wi-Fi shows it.

## Telling someone what you found

Say which Mac it is, its macOS version, what happened and the name of the report. In the app, **More tools > Report** makes
a copy with your personal details taken out. Screenshots of About This Mac show the serial number, so crop it.
