import os, sys
OUT = sys.argv[1]; os.makedirs(OUT, exist_ok=True)
G = []
def g(slug, title, os_, kw, sym, checks, fixes, tool, pro):
    G.append((slug, title, os_, kw, sym, checks, fixes, tool, pro))

# Writes the guides below into a folder:  python3 _make_guides.py Guides/fix   (the other guides there are written by hand)
PRO_DATA = "If the files matter and nothing is backed up, stop here and get a professional before trying anything that writes to the disk."
g("win-slow","Windows PC is slow","Windows","slow sluggish laggy takes forever freezing hangs high cpu 100% disk usage fan loud crawling",
 ["Everything takes ages to open","Disk or CPU at 100% in Task Manager","Fan runs constantly"],
 ["Restart (not shut down): Start > Power > Restart. Fast Startup means Shut down does not clear everything.","Press Ctrl+Shift+Esc to open Task Manager, click Processes, sort by CPU, Memory and Disk to see what is hogging it.","Check free space: Settings > System > Storage. Under 10% free slows Windows down."],
 ["Close or uninstall the program at the top of Task Manager if you don't need it (Settings > Apps > Installed apps).","Turn off start-up apps: Task Manager > Startup apps, right-click > Disable for anything not needed.","Free space with Settings > System > Storage > Cleanup recommendations.","Run Windows Update: Settings > Windows Update > Check for updates.","Scan for malware: Windows Security > Virus & threat protection > Quick scan.","If the disk is an old hard drive (not SSD), check its health; an SSD upgrade is the biggest speed-up for old PCs."],
 "slowpc, lifesupport","The disk shows SMART warnings, clicks, or the PC is slow even in Safe Mode: the hardware may be failing.")
g("mac-slow","Mac is slow","Mac","slow sluggish spinning beachball beach ball rainbow wheel laggy hangs fan loud",
 ["Spinning beach ball","Apps take ages to open","Fans loud"],
 ["Restart: Apple menu > Restart.","Open Activity Monitor (Applications > Utilities), sort the CPU and Memory columns; Memory Pressure should be green.","Check storage: Apple menu > System Settings > General > Storage."],
 ["Quit the app at the top of Activity Monitor if you don't need it.","Remove login items: System Settings > General > Login Items & Extensions.","Free up space (see the Mac storage full guide).","Update macOS: System Settings > General > Software Update.","Start once in Safe Mode to clear caches (Apple silicon: shut down, hold the power button until 'Loading startup options', select the disk, hold Shift and click Continue in Safe Mode; Intel: hold Shift at startup), then restart normally."],
 "slowpc, lifesupport","Slow even in Safe Mode, or Disk Utility First Aid reports errors it cannot fix.")
g("win-wont-boot","Windows won't start or keeps restarting (boot loop)","Windows","computer won't start wont boot boot loop keeps restarting restarting keeps rebooting automatic repair preparing automatic repair stuck spinning dots startup",
 ["Loops on 'Preparing Automatic Repair'","Restarts before reaching the sign-in screen","Stuck on spinning dots"],
 ["Unplug every USB device except keyboard and mouse, then try again.","Hold the power button 10 seconds to fully power off, then start.","Note any error code shown on screen.","If Windows asks for a BitLocker recovery key, find it at aka.ms/myrecoverykey on your phone before changing anything."],
 ["Get to the recovery menu: interrupt startup 3 times (hold power as the logo appears) to reach the Windows Recovery Environment.","Choose Troubleshoot > Advanced options > Startup Repair.","If that fails: Advanced options > Uninstall Updates > Uninstall latest quality update.","Try System Restore: Advanced options > System Restore, pick a point before the problem.","Try Safe Mode: Advanced options > Startup Settings > Restart > press 4.","Last resort: Troubleshoot > Reset this PC > Keep my files. Your files stay but your programs are removed, so copy your files off first."],
 "grab, reinstall","Disk not detected in the BIOS/UEFI, or clicking noises. "+PRO_DATA)
g("win-bsod","Blue screen (BSOD) on Windows","Windows","blue screen bsod stop code crash sad face your pc ran into a problem critical process died irql memory management whea kernel",
 ["'Your PC ran into a problem and needs to restart'","A stop code such as CRITICAL_PROCESS_DIED or IRQL_NOT_LESS_OR_EQUAL"],
 ["Write down the stop code and any file name shown (often a .sys driver).","Did it start after a new device, driver or update?"],
 ["Unplug new hardware and undo recent driver installs (Device Manager > device > Properties > Driver > Roll Back Driver).","Update Windows and drivers: Settings > Windows Update > Advanced options > Optional updates.","Check memory: search 'Windows Memory Diagnostic' > Restart now and check for problems.","Repair system files: open Terminal (Admin) and run DISM /Online /Cleanup-Image /RestoreHealth, then sfc /scannow.","If it can't boot at all, use the 'Windows won't start' guide."],
 "explain, drivers, hwdetective","Blue screens mention WHEA or hardware errors repeatedly, or the memory test finds errors: likely failing RAM, disk or overheating.")
g("mac-apple-logo","Mac stuck on Apple logo or progress bar","Mac","stuck apple logo progress bar loading bar won't start mac frozen at startup boot loop mac restarting",
 ["Apple logo with a bar that never finishes","Mac restarts over and over"],
 ["Unplug all accessories and wait 20 minutes (updates can be slow).","A nearly full disk is a common cause."],
 ["Force restart: hold the power button 10 seconds, then start again.","Try Safe Mode (keys in the 'Mac is slow' guide).","Enter macOS Recovery (Apple silicon: hold power until 'Loading startup options' > Options; Intel: Cmd+R at startup) and run Disk Utility > First Aid on the startup volume.","From Recovery choose Reinstall macOS: it keeps your files and apps.","Intel Macs only: reset NVRAM (Option+Cmd+P+R for 20 seconds)."],
 "reinstall","First Aid fails, or the disk is missing in Disk Utility. "+PRO_DATA)
g("mac-question-folder","Mac shows a flashing question-mark folder","Mac","question mark folder flashing folder no startup disk mac can't find system prohibited sign circle slash",
 ["Flashing folder with a question mark at startup","Circle with a line through it"],
 ["Wait a minute; sometimes it finds the disk.","Unplug accessories."],
 ["Enter macOS Recovery and use Apple menu > Startup Disk to pick your disk.","Run Disk Utility > First Aid on the internal disk.","If the disk appears, choose Reinstall macOS from Recovery (keeps files).","If the internal disk does not appear at all, the drive or (on older MacBooks) its cable may have failed."],
 "diskhealth","Internal disk missing in Disk Utility. "+PRO_DATA)
g("win-no-wifi","No Wi-Fi or internet on Windows","Windows","no wifi wi-fi internet not working no internet connection can't connect wireless network missing dns limited connectivity ethernet slow internet keeps dropping disconnecting phone hotspot",
 ["'No internet' globe icon","Wi-Fi list empty","Websites won't load but Wi-Fi says connected"],
 ["Does another device work on the same Wi-Fi? If not, restart the router (unplug 30 seconds).","Is Airplane mode off? Click the network icon on the taskbar."],
 ["Forget and rejoin: Settings > Network & internet > Wi-Fi > Manage known networks > Forget.","Run the troubleshooter: Settings > System > Troubleshoot > Other troubleshooters > Network and Internet.","Reset network: Settings > Network & internet > Advanced network settings > Network reset (you'll re-enter Wi-Fi passwords).","Update or reinstall the Wi-Fi driver in Device Manager > Network adapters.","Turn off any VPN or third-party firewall temporarily."],
 "network, netdrivers","The adapter is missing from Device Manager even after a driver install: hardware fault.")
g("mac-no-wifi","No Wi-Fi or internet on Mac","Mac","no wifi wi-fi internet not working mac can't connect wireless dns websites won't load slow internet keeps dropping disconnecting phone hotspot",
 ["Wi-Fi icon with an exclamation mark","Connected but pages won't load"],
 ["Try another device on the same network; restart the router if all fail.","Click Wi-Fi in the menu bar and check it's on."],
 ["Forget and rejoin: System Settings > Wi-Fi > (i) or ... next to the network > Forget This Network.","Turn off VPNs and content blockers (System Settings > VPN).","Hold Option and click the Wi-Fi menu > Open Wireless Diagnostics.","System Settings > Network: select Wi-Fi > ... > Delete Service, then add it back with ... > Add Service.","Update macOS."],
 "network","Wi-Fi shows 'No hardware installed'.")
g("win-no-sound","No sound on Windows","Windows","no sound audio not working speakers headphones silent volume mute no audio output device",
 ["No sound at all","Sound goes to the wrong device"],
 ["Check volume and mute (taskbar speaker icon) and the app's own volume.","Plug headphones out and in again."],
 ["Settings > System > Sound: choose the correct Output device.","Settings > System > Troubleshoot > Other troubleshooters > Audio.","Device Manager > Sound, video and game controllers > right-click the device > Update driver, or Uninstall device and restart.","Check Settings > System > Sound > Volume mixer."],
 "audio, drivers","No audio device listed at all after a driver reinstall.")
g("mac-no-sound","No sound on Mac","Mac","no sound audio not working mac speakers headphones silent volume",
 ["No sound","Sound goes to the wrong device (AirPods, TV)"],
 ["Check volume keys and mute.","Unplug headphones and disconnect Bluetooth audio."],
 ["System Settings > Sound > Output: pick the internal speakers.","Restart the Mac.","Restart the audio service: in Terminal run sudo killall coreaudiod (it restarts by itself)."],
 "audio","No output devices listed at all.")
g("printer","Printer not working","Both","printer won't print offline print queue stuck paper jam printing error printer not found scanner",
 ["Printer shows Offline","Jobs stuck in the queue","Computer can't find the printer"],
 ["Printer on, paper and ink loaded, no error light.","Printer and computer on the same Wi-Fi (or cable plugged in).","Turn the printer off and on."],
 ["Windows: Settings > Bluetooth & devices > Printers & scanners > your printer > Open print queue, cancel all jobs.","Windows: restart the Print Spooler (run services.msc > Print Spooler > Restart).","Mac: System Settings > Printers & Scanners, remove the printer (right-click > Remove) and add it again.","Install the maker's current driver, or use the built-in driverless (IPP / AirPrint) option.","Give the printer a fixed IP in the router if it keeps going offline."],
 "paperprinter","Hardware error codes on the printer's own screen.")
g("win-disk-full","Disk full on Windows","Windows","disk full low disk space storage full c drive full red bar no space out of space",
 ["C: drive bar is red","'Low disk space' warnings"],
 ["Settings > System > Storage shows what is using space."],
 ["Use Cleanup recommendations in Settings > System > Storage.","Turn on Storage Sense on the same page.","Empty the Recycle Bin and clear old installers from Downloads.","Uninstall big unused apps: Settings > Apps > Installed apps, sort by size.","Move photos and videos to an external drive or the cloud.","Run Disk Cleanup > Clean up system files to remove old update files. Leave Downloads unticked, and only tick Previous Windows installations if you won't need to go back."],
 "diskspace","Space vanishes again quickly: check for runaway logs or malware.")
g("mac-disk-full","Storage full on Mac","Mac","disk full storage full mac system data other low space startup disk almost full",
 ["'Your startup disk is almost full'","System Data is huge"],
 ["Apple menu > System Settings > General > Storage."],
 ["Use the recommendations on the Storage page (Store in iCloud, Optimise Storage, Empty Bin Automatically).","Click (i) next to Applications, Documents etc. to delete large files.","Delete old iPhone/iPad backups: Storage > iOS Files.","Restart: System Data often shrinks after caches clear.","Move photos and videos to an external drive."],
 "diskspace","The disk is full and the Mac won't start: back up from Recovery first.")
g("frozen-app","An app is frozen or not responding","Both","frozen app not responding stuck program hangs force quit unresponsive crash crashing keeps crashing",
 ["'Not responding' in the title bar","Spinning wheel in one app"],
 ["Wait a minute; it may be busy saving."],
 ["Windows: Ctrl+Shift+Esc > select the app > End task.","Mac: Option+Cmd+Esc > select the app > Force Quit.","Update the app.","If it crashes on start, reinstall it.","Windows: Settings > Apps > Installed apps > the app > Advanced options > Repair, then Reset."],
 "apps, explain","Many different apps crash: check memory and disk health.")
g("win-update-stuck","Windows Update stuck or failing","Windows","windows update stuck failed error 0x8 update loop undoing changes working on updates pending restart",
 ["Stuck at a percentage","'We couldn't complete the updates. Undoing changes'","Error codes starting 0x8"],
 ["Wait: big updates can take an hour. If the disk light blinks it's still working.","Check free space (aim for 20 GB free)."],
 ["Restart and try again.","Settings > System > Troubleshoot > Other troubleshooters > Windows Update.","Run DISM /Online /Cleanup-Image /RestoreHealth, then sfc /scannow in Terminal (Admin).","Pause updates, restart, then resume.","Settings > System > Recovery > 'Fix problems using Windows Update' reinstalls the current version keeping files and apps."],
 "apps, reinstall","Update loop stops it booting: see the 'Windows won't start' guide.")
g("mac-update-stuck","macOS update stuck or won't install","Mac","mac update stuck software update won't install macos install failed preparing update",
 ["Update stuck at 'Preparing'","Install fails"],
 ["Plug in power; check free space (macOS updates need 20+ GB).","Wait 30+ minutes before giving up."],
 ["Restart and retry System Settings > General > Software Update.","Start in Safe Mode and install from there.","Install from Recovery: Reinstall macOS (keeps files)."],
 "reinstall","The update fails from Recovery too.")
g("which-account","Not sure which account or email the computer uses","Both","which account forgot email apple id apple account microsoft account which login username forgot account name sign in",
 ["Don't know which email the computer or app store uses"],
 ["Windows: Settings > Accounts > Your info shows the Microsoft account or 'Local account'.","Mac: System Settings shows the Apple Account name at the top of the sidebar."],
 ["Search old emails for welcome messages from Microsoft or Apple.","Microsoft: use the official account recovery page (account.live.com) with your phone or email.","Apple: use iforgot.apple.com, or check Settings on the owner's iPhone.","Only the owner should recover an account; Unbrick never bypasses passwords."],
 "passwords","You are not the account owner: the owner must recover it themselves.")
g("external-drive","External drive or USB stick not showing","Both","external drive not showing usb stick not detected hard drive not recognised recognized doesn't appear unreadable initialise initialize",
 ["Plugged in but nothing appears","Asks to format or initialise"],
 ["Try another cable and port, plug in directly (no hub).","Does it spin up or light up?"],
 ["Windows: right-click Start > Disk Management. If listed without a letter, right-click > Change Drive Letter and Paths.","Mac: Finder > Settings > General > tick External disks; Disk Utility > View > Show All Devices, then Mount.","Do NOT format when asked; recover the files first.","Run First Aid (Mac) or chkdsk (Windows) only once the files are safe elsewhere."],
 "diskhealth, deeprecover, disksurgeon","Clicking, beeping or not spinning: "+PRO_DATA)
g("battery","Laptop battery drains fast or won't charge","Both","battery drain dies fast won't charge plugged in not charging battery health swollen",
 ["Battery life much shorter","'Plugged in, not charging'"],
 ["Try another outlet and charger.","Battery health: Mac System Settings > Battery > Battery Health (i); Windows run powercfg /batteryreport in Terminal."],
 ["Windows: Settings > System > Power & battery shows battery-hungry apps.","Mac: System Settings > Battery shows app usage.","Lower screen brightness; use Energy saver (Windows) or Low Power Mode (Mac).","Update the system and BIOS/firmware.","Macs may hold at 80% on purpose (Optimised Battery Charging)."],
 "battery","Swollen battery (lifting trackpad or case): stop using it and get it replaced.")
g("overheating","Computer overheating or fan always loud","Both","overheating hot fan loud fan noise thermal shuts down by itself burning",
 ["Hot to the touch","Fan roars","Turns off suddenly"],
 ["Use it on a hard surface, not a bed.","Check Task Manager / Activity Monitor for a program using lots of CPU."],
 ["Close or remove the heavy program.","Power off and clean the vents with short puffs of compressed air.","Update the system and BIOS.","Use a lower power mode.","Old laptops: thermal paste replacement (a pro job)."],
 "hwdetective, lifesupport","It shuts down from heat even when idle.")
g("adware","Pop-ups, adware or fake virus warnings","Both","pop ups popups pop-ups adware fake virus warning scareware ads everywhere notifications spam call this number tech support scam",
 ["Ads everywhere","'Your PC is infected, call this number'"],
 ["Never call numbers from pop-ups; close the tab (Ctrl+W / Cmd+W) or force-quit the browser."],
 ["Block site notifications: Chrome Settings > Privacy and security > Site settings > Notifications; Safari Settings > Websites > Notifications.","Uninstall unknown programs (Windows Settings > Apps > Installed apps; Mac Applications folder).","Remove unknown browser extensions.","Windows: Windows Security > Virus & threat protection > Scan options > Microsoft Defender Antivirus (offline scan).","Mac: check System Settings > General > Login Items & Extensions."],
 "scamcheck, browser, shield","You gave a scammer remote access or payment details: disconnect from the internet, call your bank, change passwords from another device.")
g("browser-hijack","Browser homepage or search engine hijacked","Both","browser hijacked homepage changed search engine changed redirect yahoo bing redirect new tab extension",
 ["Searches go to an odd site","Homepage changed by itself"],
 ["Look for unknown extensions."],
 ["Chrome: Settings > Reset settings > Restore settings to their original defaults.","Edge: Settings > Reset settings.","Safari: Settings > Extensions, remove unknown ones; Settings > General, set the homepage.","Firefox: Help > More troubleshooting information > Refresh Firefox.","Chrome says 'Managed by your organisation' on a home computer: close the browser and run Everyday fixes, which removes forced settings and can undo it. Not on a work or school computer."],
 "browser, apps, scamcheck","Settings change back after resetting.")
g("bluetooth","Bluetooth device won't connect","Both","bluetooth won't connect pair pairing headphones airpods mouse keyboard speaker",
 ["Device not found","Connects then drops"],
 ["Charge the device; put it in pairing mode.","Turn Bluetooth off and on."],
 ["Remove the device and pair again (Windows Settings > Bluetooth & devices; Mac System Settings > Bluetooth > (i) > Forget This Device).","Move away from USB 3 hubs and Wi-Fi routers.","Windows: update the Bluetooth driver in Device Manager.","Restart the computer."],
 "bluetooth","Bluetooth missing from Settings entirely.")
g("display","Screen problems: black, flickering or external monitor not working","Both","black screen display flickering monitor not detected no signal external monitor hdmi resolution blurry screen",
 ["Black screen but the computer is on","External monitor says 'No signal'","Flicker"],
 ["Check cables and the monitor's input source.","Windows: press Win+Ctrl+Shift+B to restart the graphics driver."],
 ["Windows: Settings > System > Display > Multiple displays > Detect.","Mac: System Settings > Displays (hold Option to show Detect Displays).","Update or roll back the graphics driver (Windows Device Manager > Display adapters).","Try another cable or port.","Set the recommended resolution and refresh rate."],
 "display, projector","Lines or blotches on the built-in screen: panel or cable fault.")
g("keyboard-trackpad","Keyboard, mouse or trackpad not working","Both","keyboard not working trackpad touchpad mouse not working keys typing wrong characters cursor stuck",
 ["Keys don't respond or type the wrong letters","Cursor doesn't move"],
 ["Try an external USB keyboard/mouse.","Check batteries and Bluetooth for wireless ones."],
 ["Windows touchpad: Settings > Bluetooth & devices > Touchpad, make sure it's on (or press the Fn touchpad key).","Wrong characters: check the keyboard layout (Windows Settings > Time & language > Language & region; Mac System Settings > Keyboard > Text Input).","Turn off Sticky/Filter Keys (Windows Settings > Accessibility > Keyboard; Mac System Settings > Accessibility > Keyboard).","Update drivers (Windows)."],
 "peripherals","Liquid spill: power off immediately and get it checked.")
g("email","Outlook or Mail not sending or receiving","Both","outlook not working email not sending receiving mail app password prompt keeps asking outbox stuck",
 ["Emails stuck in Outbox","Keeps asking for the password"],
 ["Check webmail in a browser works.","Check the internet works."],
 ["Classic Outlook: File > Account Settings > Account Settings > select account > Repair.","Remove and re-add the account.","Mac Mail: Mailbox > Take All Accounts Online; Window > Connection Doctor.","Delete messages with huge attachments from the Outbox.","Sign in again through the provider's own page if it uses modern sign-in."],
 "network, apps","Account locked or hacked: secure it on the provider's official site.")
g("time-machine","Time Machine backup not working","Mac","time machine backup failed backup disk not available mac backup restore files",
 ["'Backup failed'","Backup disk not available"],
 ["Plug in the backup disk; check it appears in Finder."],
 ["System Settings > General > Time Machine: remove and re-add the backup disk.","Run Disk Utility First Aid on the backup disk.","To restore: open the folder in Finder, then Time Machine in the menu bar > Browse Time Machine Backups."],
 "backups","Backup disk makes noises: replace it.")
g("file-history","File History or Windows Backup not working","Windows","file history windows backup restore previous version backup failed",
 ["Backups stopped","Can't find old versions"],
 ["Check the backup drive is connected."],
 ["Control Panel > System and Security > File History: select the drive, Turn on.","The Windows Backup app backs up folders, apps and settings to OneDrive.","Restore: right-click a file > Show more options > Restore previous versions."],
 "backups","Backup drive failing.")
g("activation","Windows not activated","Windows","activate windows not activated watermark product key license licence activation error",
 ["'Activate Windows' watermark"],
 ["Settings > System > Activation shows the status."],
 ["Click Troubleshoot on the Activation page (signed in with the Microsoft account linked to the licence).","After a hardware change choose 'I changed hardware on this device recently'.","Enter a genuine product key on that page.","Unbrick never cracks or bypasses activation."],
 "reinstall","The licence was never genuine: buy one.")
g("permissions","Access denied or permission errors","Both","access denied permission denied can't open folder you need permission locked file read only",
 ["'Access denied'","'You don't have permission'"],
 ["Are you signed in as the account that owns the files?"],
 ["Only change permissions on your own files, never on the Windows, Program Files or System folders.","Windows: right-click folder > Properties > Security > Edit to add your account; or Advanced > Owner > Change.","Mac: select the folder > File > Get Info > Sharing & Permissions, click the lock, add yourself.","Windows: Controlled folder access may block apps: Windows Security > Virus & threat protection > Manage ransomware protection.","Mac: System Settings > Privacy & Security > Files and Folders / Full Disk Access for the app."],
 "fileopen, explain","Files renamed with odd extensions and a ransom note: ransomware; disconnect and get help.")
g("win-black-after-login","Black screen or no taskbar after signing in to Windows","Windows","black screen after login desktop not loading explorer crashed taskbar missing please wait",
 ["Black screen with only a cursor","Taskbar missing"],
 ["Press Ctrl+Shift+Esc; if Task Manager opens, Windows is running."],
 ["In Task Manager: Run new task > explorer.exe.","Restart Windows Explorer from Task Manager > Processes.","Boot in Safe Mode and uninstall recent apps.","Create a new user to test whether your profile is damaged."],
 "undo, explain","Profile damaged and files needed: back up first.")
g("mac-login-loop","Mac returns to the login screen","Mac","mac login loop won't log in returns to login window",
 ["Logs in then goes back to the login window"],
 ["Check the disk isn't full."],
 ["Start in Safe Mode and log in.","Remove login items.","Reinstall macOS from Recovery (keeps files)."],
 "diskspace","Forgotten password: only the owner should reset it through Apple's official methods.")
g("camera-mic","Camera or microphone not working","Both","camera not working webcam microphone mic zoom teams no video black camera can't hear me",
 ["Black camera in calls","Others can't hear you"],
 ["Check the camera privacy shutter or Fn camera key.","Check the app picked the right device."],
 ["Windows: Settings > Privacy & security > Camera / Microphone, allow access.","Mac: System Settings > Privacy & Security > Camera / Microphone, allow the app.","Close other apps using the camera.","Update drivers (Windows)."],
 "peripherals, meetingroom","Device missing from Device Manager / System Information.")
g("time-clock","Wrong time or date, website security errors","Both","wrong time clock wrong date certificate error your connection is not private time zone",
 ["Clock wrong","Every website shows a certificate error"],
 ["Check the date and year."],
 ["Windows: Settings > Time & language > Date & time > Set time automatically, Sync now.","Mac: System Settings > General > Date & Time > Set time and date automatically.","Clock resets every boot on an old PC: the CMOS battery needs replacing."],
 "apps, network","Repeated clock loss: replace the CMOS battery.")
g("usb-ports","USB port not working","Both","usb port not working usb device not recognized unknown device usb error",
 ["'USB device not recognized'"],
 ["Try a different port and cable."],
 ["Windows: Device Manager > Universal Serial Bus controllers > uninstall the item with a warning, restart.","Turn off USB selective suspend (Control Panel > Power Options > Change plan settings > Advanced).","Mac: shut down for 30 seconds and start again."],
 "peripherals, usbguard","Port physically loose or a burnt smell.")
g("hacked","Worried the computer is hacked or has a virus","Both","hacked virus malware ransomware trojan remote access someone controlling suspicious infected spyware",
 ["Mouse moves by itself","Unknown programs","Friends get spam from you"],
 ["Disconnect from the internet if someone is controlling it right now."],
 ["Windows: run a Microsoft Defender offline scan.","Uninstall remote-access tools you didn't install (AnyDesk, TeamViewer etc.).","Change passwords from a different, clean device and turn on two-step verification.","Mac: check Login Items and System Settings > General > Device Management for unknown profiles."],
 "scamcheck, shield","Money taken or ransomware: contact your bank and the police; get professional help.")
g("cloud-sync","OneDrive or iCloud not syncing","Both","onedrive not syncing icloud drive not syncing cloud files missing sync stuck",
 ["Sync stuck","Files missing in the cloud"],
 ["Check you are signed in and have cloud storage left."],
 ["OneDrive: click the cloud icon > settings > Pause syncing, then Resume; or reset OneDrive.","iCloud: System Settings > your name > iCloud > iCloud Drive: check it's on (download files before turning it off).","Check file names for unsupported characters."],
 "backups","Files deleted in the cloud: check the online recycle bin quickly.")
g("win-start-search","Start menu or search not working","Windows","start menu not working search not working taskbar unresponsive windows key does nothing",
 ["Start won't open","Search finds nothing"],
 ["Restart Windows Explorer from Task Manager."],
 ["Run DISM /Online /Cleanup-Image /RestoreHealth, then sfc /scannow.","Install updates: Settings > Windows Update.","Create a new user to test."],
 "apps, reinstall","Still broken after a repair install.")
g("mac-app-wont-open","Mac app won't open (damaged or can't be verified)","Mac","app won't open mac can't be opened damaged unidentified developer gatekeeper could not verify",
 ["'App is damaged and can't be opened'","'Apple could not verify'"],
 ["Only open apps from makers you trust."],
 ["Re-download from the App Store or the developer's website.","If you trust it: try to open it once, then System Settings > Privacy & Security > scroll down > Open Anyway.","Update the app for the current macOS."],
 "scamcheck","The source of the app is unknown: don't open it.")
g("old-computer","Old computer no longer supported","Both","old computer unsupported windows 10 end of support can't upgrade windows 11 old mac no updates",
 ["'This PC doesn't currently meet Windows 11 requirements'","Mac no longer gets updates"],
 ["Windows: PC Health Check app. Mac: Apple menu > About This Mac."],
 ["Windows 10 support ended on 14 October 2025. Home PCs can still get security fixes until October 2027: look for 'Enrol now' in Settings > Windows Update. Or upgrade to Windows 11 if the PC allows it.","Consider ChromeOS Flex or Linux for very old machines.","Back up first whatever you choose."],
 "lifesupport, secureboot","Hardware too old for any supported system.")
g("random-shutdown","Computer turns off or restarts randomly","Both","turns off randomly shuts down randomly restarts randomly power cuts out sudden shutdown",
 ["Turns off without warning"],
 ["Check for overheating and try another charger."],
 ["Windows: Event Viewer > Windows Logs > System, look for Kernel-Power 41 and the events just before.","Check temperatures and clean the vents.","Test memory: Windows Memory Diagnostic; Mac Apple Diagnostics (Apple silicon: hold power, then Cmd+D at startup options; Intel: hold D at startup)."],
 "hwdetective, explain","Power supply or battery failure suspected.")
g("files-deleted","Deleted or lost files","Both","deleted files lost files disappeared vanished recover recycle bin trash emptied accidentally deleted missing documents photos gone",
 ["Files gone"],
 ["Check the Recycle Bin / Bin, and cloud recycle bins.","STOP using the computer heavily: new writes overwrite deleted data."],
 ["Restore from the Recycle Bin / Bin.","Windows: Restore previous versions / File History.","Mac: Time Machine.","Use Unbrick's Recover files page (Mac and Linux) or Deep Recovery, and save to a different drive. On most SSDs, files emptied from the bin are usually gone for good, so try backups first."],
 "deeprecover, brokenfiles","Very important files on a failing drive: "+PRO_DATA)
g("no-internet-after-reinstall","No internet after reinstalling Windows (no network driver)","Windows","no internet after reinstall fresh install no wifi driver no ethernet driver network adapter missing no network adapters other devices ethernet controller network controller code 28 can't get online to download drivers",
 ["Fresh Windows shows no Wi-Fi networks at all","Device Manager has 'Network controller' or 'Ethernet controller' under Other devices with a yellow mark","Settings > Network shows no Wi-Fi or Ethernet section"],
 ["Device Manager (right-click Start): look under Network adapters and Other devices.","Is Wi-Fi switched off in the BIOS or by a key with an aerial symbol?"],
 ["Run Unbrick 'No internet after reinstall' and press Fix: it names the chip (e.g. Intel AX201) and installs the matching driver if the stick has the driver pack. The download doesn't include the pack: on a computer with internet, run python3 ScanAndFix/netdrivers-fetch.py first.","Plan B, Android phone: plug in by USB, then Settings > Network & internet > Hotspot & tethering > USB tethering. Windows has the driver built in.","Plan B, iPhone: Personal Hotspot over USB needs Apple's driver; use an Android phone or a USB Ethernet adapter if it doesn't appear.","Once online, run 'Missing drivers' or Settings > Windows Update > Advanced options > Optional updates for the rest.","No match on the stick: on another computer get the driver from the PC maker's support page, copy the folder to the stick's Tools/netdrivers, press Fix again."],
 "netdrivers, drivers","The adapter doesn't appear in Device Manager at all, even under Other devices: it may be switched off in the BIOS or faulty.")
g("laptop-dead","Laptop won't turn on at all (dead)","Both","dead laptop won't turn on no power no lights black screen nothing happens power button bring back to life revive macbook dell hp lenovo surface",
 ["Pressing power does nothing","Lights or fan come on but the screen stays black"],
 ["Case bulging or trackpad lifting? The battery is swollen: stop, don't charge it. Got wet? Unplug it and keep it off.","Any light, fan or beep means it is on and the screen is the problem: try a TV or monitor.","Try another wall socket and charge for 30 minutes."],
 ["Unplug everything except the charger.","Do the power reset for your maker: run 'Laptop won't turn on' in Unbrick on another computer and type the maker.","Try another charger of the same type and power.","If it lights up but won't start: start it from the Unbrick stick, which checks the disk and start-up files. This can't help if there are no lights at all."],
 "nopower, revive","Nothing works: the battery, charging socket or main board has failed. The files are usually still safe on the disk.")
# Where each tool is in the app (the card's name in gui.html), and what to know first. Checked by tests/test_audit_claims.py.
T={"slowpc":"Slow computer doctor","lifesupport":"Life support","grab":"Copy my files off","reinstall":"Reinstall (keeping your files)","explain":"Explain what went wrong",
 "drivers":"Missing drivers","hwdetective":"Hardware detective","diskhealth":"Disk health","network":"Internet doctor","netdrivers":"No internet after reinstall (Windows only)",
 "audio":"Audio doctor","paperprinter":"Printer doctor (paper)","diskspace":"Disk space doctor","apps":"Everyday fixes","passwords":"Forgot a password","deeprecover":"Deep Recovery",
 "disksurgeon":"Disk surgeon (Mac and Linux only)","battery":"Battery and power doctor","scamcheck":"Scam and spying check","browser":"Browser reset helper","shield":"Defender shield (Windows only)",
 "bluetooth":"Bluetooth doctor","display":"Display doctor","projector":"Projector and No signal doctor","peripherals":"Peripheral doctor","backups":"Backups","fileopen":"Files that won't open",
 "undo":"Undo the last change","meetingroom":"Meeting-room and video-call doctor","usbguard":"USB guard","secureboot":"Secure Boot 2026","brokenfiles":"Repair broken files","nopower":"Laptop won't turn on",
 "revive":"Back from the dead"}
OFFLINE=("win-wont-boot","mac-apple-logo","mac-question-folder","mac-login-loop")
for slug,title,os_,kw,sym,checks,fixes,tool,pro in G:
    L=[f"# {title}","",f"keywords: {kw}",f"os: {os_}",f"tool: {tool}","","## Symptoms"]+[f"- {s}" for s in sym]
    L+=["","## Quick checks"]+[f"- {s}" for s in checks]
    L+=["","## Fixes (safest first)"]+[f"{i}. {s}" for i,s in enumerate(fixes,1)]
    L+=["","## Unbrick tool"]+[f"- More tools > {T[t]}" for t in tool.split(", ")]+({"win-wont-boot":["- Can't get in at all? Start the PC from the Unbrick stick and let it check the disk. Then use More tools > Boot doctor. It can't open a disk locked with BitLocker."]}.get(slug) or (["- These only help if the Mac still starts. The stick can't repair macOS from outside: use macOS Recovery as above."] if slug in OFFLINE else []))+["","## When to stop and get a pro",f"- {pro}","- Always back up important files before bigger fixes.",""]
    open(os.path.join(OUT,slug+".md"),"w",encoding="utf-8").write("\n".join(L))
print(len(G))
