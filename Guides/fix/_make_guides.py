import os, sys
OUT = sys.argv[1]; os.makedirs(OUT, exist_ok=True)
G = []
def g(slug, title, os_, kw, sym, checks, fixes, tool, pro):
    G.append((slug, title, os_, kw, sym, checks, fixes, tool, pro))

# Writes the guides below into a folder:  python3 _make_guides.py Guides/fix   (the other guides there are written by hand)
PRO_DATA = "If the files matter and nothing is backed up, stop here and get a professional before trying anything that writes to the disk."
SAFE_MAC = "Apple silicon: shut down, hold the power button until 'Loading startup options', pick the disk, then hold Shift and click Continue in Safe Mode. Intel: hold Shift as it starts."
RECOVERY = "Apple silicon: shut down, hold the power button until 'Loading startup options', then Options. Intel: hold Cmd+R as it starts."
g("spill","Spilled something on the computer, or it got wet","Both","spilled spill water coffee tea juice beer drink liquid wet soaked rain dropped in water",
 ["Liquid on the keyboard or inside, even if it still works"],
 ["With dry hands, pull out the charger. Then switch it off now: hold the power button for 10 seconds. Don't wait to see if it keeps working.","Unplug everything else. If the battery comes out by hand, take it out."],
 ["Wipe off what you can see. Stand a laptop open and upside down, like a tent, so the liquid runs away from the inside.","Leave it off and unplugged for at least 2 days somewhere warm and airy. No hairdryer and no oven.","Only when it is completely dry, try it. If it starts, copy your files off straight away: damage can show weeks later."],
 "grab, nopower","It was anything other than clean water, or the files matter: don't switch it on at all. Take it to a repair shop to be cleaned, the same day if you can.")
g("disk-failing","The disk is failing, clicking or giving errors","Both","hard drive failing dying hard disk clicking noise grinding beeping smart warning disk error bad sectors read errors ssd failing making clicking noise",
 ["Clicking or grinding noises","A SMART warning, or 'back up your data'","Files take ages to open, or give errors"],
 ["Copy your files off first, while it still works. Don't run repairs, chkdsk or a virus scan before that: they can finish the disk off."],
 ["Run 'Copy my files off' in Unbrick. It takes the newest and smallest files first and skips damaged spots.","Open a few of the copied files to check they are really there.","Run Disk health to see what the disk says about itself.","Replace the disk and put your files back. A failing disk doesn't get better."],
 "grab, diskhealth","Loud clicking, or the disk doesn't show up at all: switch off now and ask a data recovery company. Every minute it runs can lose more.")
g("file-wont-open","A file, photo or video won't open","Both","file won't open can't open file photo won't open picture won't open video won't play can't open pdf word document excel corrupt corrupted damaged zip heic unsupported format",
 ["'The file is damaged' or 'unsupported format'","A photo stops halfway, or a video won't play"],
 ["Try it in another app or on another device: VLC for videos, a web browser for PDFs and photos.","Look for another copy: the email it came in, your cloud storage, the camera card."],
 ["Run 'Files that won't open' in Unbrick: it reads what the file really is and names a free app that opens it.","Run 'Repair broken files': it saves what it can into a new copy. The original is never changed.","Windows: right-click the file > Show more options > Restore previous versions."],
 "fileopen, brokenfiles","Many files went bad at once: the disk may be failing, so copy your files off first. If their names changed and a note asks for money, see 'Hacked, scammed or a virus'.")
g("win-slow","Windows PC is slow","Windows","slow sluggish laggy speed up make faster clean up low memory out of memory takes forever freezing hangs high cpu 100% disk usage fan loud crawling",
 ["Everything takes ages to open","Disk or CPU at 100% in Task Manager","Fan runs constantly"],
 ["Restart (not shut down): Start > Power > Restart. Fast Startup means Shut down does not clear everything.","Press Ctrl+Shift+Esc to open Task Manager, click Processes, sort by CPU, Memory and Disk to see what is hogging it.","Check free space: Settings > System > Storage. Under 10% free slows Windows down."],
 ["Close or uninstall the program at the top of Task Manager if you don't need it (Settings > Apps > Installed apps).","Turn off start-up apps: Task Manager > Startup apps, right-click > Disable for anything not needed.","Free space with Settings > System > Storage > Cleanup recommendations.","Run Windows Update: Settings > Windows Update > Check for updates.","Scan for malware: Windows Security > Virus & threat protection > Quick scan.","If the disk is an old hard drive (not SSD), check its health; an SSD upgrade is the biggest speed-up for old PCs."],
 "slowpc, lifesupport","The disk shows SMART warnings, clicks, or the PC is slow even in Safe Mode: the hardware may be failing.")
g("mac-slow","Mac is slow","Mac","slow sluggish speed up make faster clean up low memory out of memory spinning beachball beach ball rainbow wheel laggy hangs fan loud",
 ["Spinning beach ball","Apps take ages to open","Fans loud"],
 ["Restart: Apple menu > Restart.","Open Activity Monitor (Applications > Utilities), sort the CPU and Memory columns; Memory Pressure should be green.","Check storage: Apple menu > System Settings > General > Storage."],
 ["Quit the app at the top of Activity Monitor if you don't need it.","Remove login items: System Settings > General > Login Items & Extensions.","Free up space (see the Mac storage full guide).","Update macOS: System Settings > General > Software Update.","Start once in Safe Mode, which clears caches, then restart normally. "+SAFE_MAC],
 "slowpc, lifesupport","Slow even in Safe Mode, or Disk Utility First Aid reports errors it cannot fix.")
g("win-wont-boot","Windows won't start or keeps restarting (boot loop)","Windows","computer won't start wont boot boot loop keeps restarting restarting keeps rebooting automatic repair preparing automatic repair stuck pc keeps restarting spinning dots startup no boot device found operating system not found bootmgr is missing inaccessible boot device",
 ["Loops on 'Preparing Automatic Repair'","Restarts before reaching the sign-in screen","Stuck on spinning dots"],
 ["Unplug every USB device except keyboard and mouse, then try again.","Hold the power button 10 seconds to fully power off, then start.","Note any error code shown on screen.","If Windows asks for a BitLocker recovery key, find it at aka.ms/myrecoverykey on your phone before changing anything."],
 ["Get to the recovery menu: interrupt startup 3 times (hold power as the logo appears) to reach the Windows Recovery Environment.","Choose Troubleshoot > Advanced options > Startup Repair.","If that fails: Advanced options > Uninstall Updates > Uninstall latest quality update.","Try System Restore: Advanced options > System Restore, pick a point before the problem.","Try Safe Mode: Advanced options > Startup Settings > Restart > press 4.","Last resort: Troubleshoot > Reset this PC > Keep my files. Your files stay but your programs are removed, so copy your files off first."],
 "grab, reinstall","Disk not detected in the BIOS/UEFI, or clicking noises. "+PRO_DATA)
g("win-bsod","Blue screen (BSOD) on Windows","Windows","blue screen bsod stop code crash sad face your pc ran into a problem critical process died irql memory management whea bad ram faulty memory",
 ["'Your PC ran into a problem and needs to restart'","A stop code such as CRITICAL_PROCESS_DIED or IRQL_NOT_LESS_OR_EQUAL"],
 ["Write down the stop code and any file name shown (often a .sys driver).","Did it start after a new device, driver or update?"],
 ["Unplug new hardware and undo recent driver installs (Device Manager > device > Properties > Driver > Roll Back Driver).","Update Windows and drivers: Settings > Windows Update > Advanced options > Optional updates.","Check memory: search 'Windows Memory Diagnostic' > Restart now and check for problems.","Repair system files: open Terminal (Admin) and run DISM /Online /Cleanup-Image /RestoreHealth, then sfc /scannow.","If it can't boot at all, use the 'Windows won't start' guide."],
 "explain, drivers, hwdetective","Blue screens mention WHEA or hardware errors repeatedly, or the memory test finds errors: likely failing RAM, disk or overheating.")
g("mac-apple-logo","Mac stuck on Apple logo or progress bar","Mac","stuck apple logo progress bar loading bar won't start mac frozen at startup boot loop mac restarting",
 ["Apple logo with a bar that never finishes","Mac restarts over and over"],
 ["Unplug everything except the charger, then wait: after an update the bar can take an hour."],
 ["Force restart: hold the power button for 10 seconds, then start it again.","Intel Macs only: start it holding Option+Cmd+P+R for 20 seconds (this resets a few start-up settings, not your files).","Start in Safe Mode. "+SAFE_MAC+" If that works, free some space: a nearly full disk is a common cause.","Open macOS Recovery and run Disk Utility > First Aid on the disk. "+RECOVERY,"From Recovery choose Reinstall macOS: it keeps your files and apps."],
 "reinstall","First Aid fails, or the disk is missing in Disk Utility. "+PRO_DATA)
g("mac-question-folder","Mac shows a flashing question-mark folder","Mac","question mark folder flashing folder no startup disk mac can't find system prohibited sign circle slash",
 ["Flashing folder with a question mark at startup","Circle with a line through it"],
 ["Unplug accessories and wait a minute; sometimes it finds the disk."],
 ["Open macOS Recovery and use Apple menu > Startup Disk to pick your disk. "+RECOVERY,"Still in Recovery: Disk Utility > First Aid on the internal disk.","If the disk is there, choose Reinstall macOS (keeps your files).","If the disk isn't listed at all, it or (on older MacBooks) its cable may have failed."],
 "diskhealth","Internal disk missing in Disk Utility. "+PRO_DATA)
g("win-no-wifi","No Wi-Fi or internet on Windows","Windows","no wifi wi-fi internet not working no internet connection can't connect wireless network missing dns limited connectivity websites pages won't load buffering ethernet slow internet keeps dropping disconnecting phone hotspot",
 ["'No internet' globe icon","Wi-Fi list empty","Websites won't load but Wi-Fi says connected"],
 ["Does another device work on the same Wi-Fi? If not, restart the router (unplug 30 seconds).","Is Airplane mode off? Click the network icon on the taskbar."],
 ["Forget and rejoin: Settings > Network & internet > Wi-Fi > Manage known networks > Forget.","Run the troubleshooter: Settings > System > Troubleshoot > Other troubleshooters > Network and Internet.","Reset network: Settings > Network & internet > Advanced network settings > Network reset (you'll re-enter Wi-Fi passwords).","Update or reinstall the Wi-Fi driver in Device Manager > Network adapters.","Turn off any VPN or third-party firewall temporarily."],
 "network, netdrivers","The adapter is missing from Device Manager even after a driver install: hardware fault.")
g("mac-no-wifi","No Wi-Fi or internet on Mac","Mac","no wifi wi-fi internet not working mac can't connect wireless dns websites pages won't load buffering slow internet keeps dropping disconnecting phone hotspot",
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
g("frozen-app","An app is frozen or not responding","Both","frozen app not responding stuck program hangs force quit unresponsive crash crashing keeps crashing word excel chrome freezes",
 ["'Not responding' in the title bar","Spinning wheel in one app"],
 ["Wait a minute; it may be busy saving."],
 ["Windows: Ctrl+Shift+Esc > select the app > End task.","Mac: Option+Cmd+Esc > select the app > Force Quit.","Update the app.","If it crashes on start, reinstall it.","Windows: Settings > Apps > Installed apps > the app > Advanced options > Repair, then Reset."],
 "apps, explain","Many different apps crash: check memory and disk health.")
g("win-update-stuck","Windows Update stuck or failing","Windows","windows update stuck failed update failed update error 0x8 update loop undoing changes working on updates pending restart",
 ["Stuck at a percentage","'We couldn't complete the updates. Undoing changes'","Error codes starting 0x8"],
 ["Wait: big updates can take an hour. If the disk light blinks it's still working.","Check free space (aim for 20 GB free)."],
 ["Restart and try again.","Settings > System > Troubleshoot > Other troubleshooters > Windows Update.","Run DISM /Online /Cleanup-Image /RestoreHealth, then sfc /scannow in Terminal (Admin).","Pause updates, restart, then resume.","Settings > System > Recovery > 'Fix problems using Windows Update' reinstalls the current version keeping files and apps."],
 "apps, reinstall","Update loop stops it booting: see the 'Windows won't start' guide.")
g("mac-update-stuck","macOS update stuck or won't install","Mac","mac update stuck software update won't install macos install failed preparing update",
 ["Update stuck at 'Preparing'","Install fails"],
 ["Plug in power; check free space (macOS updates need 20+ GB).","Wait 30+ minutes before giving up."],
 ["Restart and retry System Settings > General > Software Update.","Start in Safe Mode and install from there. "+SAFE_MAC,"Install from Recovery: Reinstall macOS (keeps your files). "+RECOVERY],
 "reinstall","The update fails from Recovery too.")
g("which-account","Forgot a password, PIN, recovery key or which account it is","Both","forgot password forgotten pin locked out can't log in can't sign in bitlocker recovery key asking for recovery key which account forgot email apple id apple account microsoft account login username account name",
 ["Can't sign in to the computer","The PC asks for a BitLocker recovery key","Not sure which email the computer uses"],
 ["Is Caps Lock on, or the keyboard set to another language?","Windows PIN: choose 'I forgot my PIN' on the sign-in screen (needs internet)."],
 ["BitLocker recovery key: on your phone, sign in at aka.ms/myrecoverykey and match the first 8 characters of the key ID on the screen.","Microsoft account: account.live.com/password/reset.","Windows without an email address: type any wrong password once, then choose Reset password and answer the questions.","Mac: after a few wrong tries, take the reset option it offers, and follow Apple's steps.","Apple Account: iforgot.apple.com.","Which account is it? Windows: Settings > Accounts > Your info. Mac: the top of System Settings. Or search your email for a welcome message from Microsoft or Apple."],
 "passwords","It isn't your account: only its owner can get back in. Unbrick never gets round a password.")
g("external-drive","External drive or USB stick not showing","Both","external drive not showing usb stick not detected hard drive not recognised recognized doesn't appear unreadable initialise initialize",
 ["Plugged in but nothing appears","Asks to format or initialise"],
 ["Asked to format or initialise it? Say no: get the files off first.","Try another cable and port, plugged straight in (no hub).","Does it spin up or light up?"],
 ["Windows: right-click Start > Disk Management. If it's listed without a letter, right-click it > Change Drive Letter and Paths.","Mac: Finder > Settings > General > tick External disks. Or Disk Utility > View > Show All Devices, then Mount.","Listed but won't open: get the files off with Deep Recovery.","Run First Aid (Mac) or chkdsk (Windows) only once the files are safe somewhere else."],
 "diskhealth, deeprecover, disksurgeon","Clicking, beeping or not spinning: "+PRO_DATA)
g("battery","Laptop battery drains fast or won't charge","Both","battery drain dies fast won't charge plugged in not charging battery health swollen shuts down when unplugged only lasts",
 ["Battery life much shorter","'Plugged in, not charging'"],
 ["Case bulging or trackpad lifting? The battery is swollen: switch off, unplug it and don't use it again until the battery is replaced.","Try another socket and charger.","Stops at 80%? Many laptops do that on purpose to protect the battery."],
 ["See how worn it is. Mac: System Settings > Battery > Battery Health (i). Windows: More tools > Battery and power doctor.","See what uses the most: Windows Settings > System > Power & battery; Mac System Settings > Battery.","Lower the screen brightness, and use Energy saver (Windows) or Low Power Mode (Mac).","Update the system, and on Windows the BIOS from the maker's own update app."],
 "battery","Battery health is low or says 'Service': a new battery is the only cure.")
g("overheating","Computer overheating or fan always loud","Both","overheating hot fan loud fan noise thermal shuts down by itself burning",
 ["Hot to the touch","Fan roars","Turns off suddenly"],
 ["Use it on a hard surface, not a bed.","Check Task Manager / Activity Monitor for a program using lots of CPU."],
 ["Close or remove the heavy program.","Power off and clean the vents with short puffs of compressed air.","Update the system and BIOS.","Use a lower power mode.","Old laptops: thermal paste replacement (a pro job)."],
 "hwdetective, lifesupport","It shuts down from heat even when idle.")
g("adware","Pop-ups, adverts or fake virus warnings","Both","pop ups popups pop-ups adware fake virus warning scareware ads everywhere notifications spam call this number tech support scam",
 ["Ads everywhere","'Your PC is infected, call this number'"],
 ["Never call numbers from pop-ups; close the tab (Ctrl+W / Cmd+W) or force-quit the browser."],
 ["Block site notifications: Chrome Settings > Privacy and security > Site settings > Notifications; Safari Settings > Websites > Notifications.","Uninstall unknown programs (Windows Settings > Apps > Installed apps; Mac Applications folder).","Remove unknown browser extensions.","Windows: Windows Security > Virus & threat protection > Scan options > Microsoft Defender Antivirus (offline scan).","Mac: check System Settings > General > Login Items & Extensions."],
 "scamcheck, browser, shield","You gave a scammer remote access or payment details: disconnect from the internet, call your bank, change passwords from another device.")
g("browser-hijack","Browser homepage or search engine hijacked","Both","browser hijacked homepage changed search engine changed redirect yahoo bing redirect new tab extension",
 ["Searches go to an odd site","Homepage changed by itself"],
 ["Look for unknown extensions."],
 ["Chrome: Settings > Reset settings > Restore settings to their original defaults.","Edge: Settings > Reset settings.","Safari: Settings > Extensions, remove unknown ones; Settings > General, set the homepage.","Firefox: Help > More troubleshooting information > Refresh Firefox.","Chrome says 'Managed by your organisation' on a home computer: close the browser and run Everyday fixes. It takes off a forced home page or search engine (Undo puts it back) and names any forced extension. Not on a work or school computer."],
 "browser, apps, scamcheck","Settings change back after resetting.")
g("bluetooth","Bluetooth device won't connect","Both","bluetooth won't connect pair pairing headphones airpods mouse keyboard speaker",
 ["Device not found","Connects then drops"],
 ["Charge the device; put it in pairing mode.","Turn Bluetooth off and on."],
 ["Remove the device and pair again (Windows Settings > Bluetooth & devices; Mac System Settings > Bluetooth > (i) > Forget This Device).","Move away from USB 3 hubs and Wi-Fi routers.","Windows: update the Bluetooth driver in Device Manager.","Restart the computer."],
 "bluetooth","Bluetooth missing from Settings entirely.")
g("display","Screen problems: black, flickering or external monitor not working","Both","black screen display flickering monitor not detected no signal external monitor hdmi resolution blurry screen upside down sideways cracked broken white screen text too small screen too big zoomed in",
 ["Black screen but the computer is on","External monitor says 'No signal'","Flicker"],
 ["Check cables and the monitor's input source.","Windows: press Win+Ctrl+Shift+B to restart the graphics driver.","Upside down or sideways? Windows: Settings > System > Display > Display orientation > Landscape."],
 ["Windows: Settings > System > Display > Multiple displays > Detect.","Mac: System Settings > Displays (hold Option to show Detect Displays).","Update or roll back the graphics driver (Windows Device Manager > Display adapters).","Try another cable or port.","Text or picture too big, small or blurry? Windows: Settings > System > Display > Scale, and Display resolution > the one marked Recommended. Mac: System Settings > Displays."],
 "display, projector","Cracks, lines or blotches on the built-in screen: it needs a new panel or cable. Until then, plug in a TV or monitor.")
g("keyboard-trackpad","Keyboard, mouse or trackpad not working","Both","keyboard not working trackpad touchpad mouse not working keys typing wrong characters cursor stuck",
 ["Keys don't respond or type the wrong letters","Cursor doesn't move"],
 ["Try an external USB keyboard/mouse.","Check batteries and Bluetooth for wireless ones."],
 ["Windows touchpad: Settings > Bluetooth & devices > Touchpad, make sure it's on (or press the Fn touchpad key).","Wrong characters: check the keyboard layout (Windows Settings > Time & language > Language & region; Mac System Settings > Keyboard > Text Input).","Turn off Sticky/Filter Keys (Windows Settings > Accessibility > Keyboard; Mac System Settings > Accessibility > Keyboard).","Update drivers (Windows)."],
 "peripherals","Something was spilled on it: switch it off now and see the 'Spilled something' guide.")
g("email","Outlook or Mail not sending or receiving","Both","outlook not working email not sending receiving mail app password prompt keeps asking outbox stuck",
 ["Emails stuck in Outbox","Keeps asking for the password"],
 ["Check webmail in a browser works.","Check the internet works."],
 ["Classic Outlook: File > Account Settings > Account Settings > select account > Repair.","Remove and re-add the account.","Mac Mail: Mailbox > Take All Accounts Online; Window > Connection Doctor.","Delete messages with huge attachments from the Outbox.","Sign in again through the provider's own page if it uses modern sign-in."],
 "network, apps","Account locked or hacked: see the 'Hacked, scammed or a virus' guide.")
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
g("permissions","Access denied or permission errors","Both","access denied permission denied can't open folder you need permission locked file read only can't delete file in use",
 ["'Access denied'","'You don't have permission'"],
 ["Are you signed in as the account that owns the files?","'File in use', or it won't delete? Close the program using it, or restart and try again."],
 ["Only change permissions on your own files, never on the Windows, Program Files or System folders.","Windows: right-click folder > Properties > Security > Edit to add your account; or Advanced > Owner > Change.","Mac: select the folder > File > Get Info > Sharing & Permissions, click the lock, add yourself.","Windows: Controlled folder access may block apps: Windows Security > Virus & threat protection > Manage ransomware protection.","Mac: System Settings > Privacy & Security > Files and Folders / Full Disk Access for the app."],
 "fileopen, explain","Files renamed with odd extensions and a ransom note: ransomware; disconnect and get help.")
g("win-black-after-login","Black screen or no taskbar after signing in to Windows","Windows","black screen after login desktop not loading explorer crashed taskbar missing taskbar gone desktop icons missing please wait",
 ["Black screen with only a cursor","Taskbar missing"],
 ["Press Ctrl+Shift+Esc; if Task Manager opens, Windows is running."],
 ["In Task Manager: Run new task > explorer.exe.","Restart Windows Explorer from Task Manager > Processes.","Boot in Safe Mode and uninstall recent apps.","Create a new user to test whether your profile is damaged."],
 "undo, explain","Profile damaged and files needed: back up first.")
g("mac-login-loop","Mac returns to the login screen","Mac","mac login loop won't log in returns to login window",
 ["Logs in then goes back to the login window"],
 ["Restart it and try once more."],
 ["Start in Safe Mode and log in. "+SAFE_MAC,"If that works: free some space if the disk is nearly full, and remove login items in System Settings > General.","Reinstall macOS from Recovery (keeps your files). "+RECOVERY],
 "diskspace","Forgotten password: only the owner can reset it. See the 'Forgot a password' guide.")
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
g("hacked","Hacked, scammed or a virus","Both","hacked virus malware ransomware trojan spyware suspicious infected remote access someone controlling scammer scam called me from microsoft let them in gave access password stolen email hacked account hacked facebook hacked files locked encrypted strange extension asking for money ransom pay bitcoin defender turned off",
 ["The mouse moves by itself, or a caller got you to install something","Files have a strange new ending and a note asks for money","Friends get spam from you"],
 ["Go offline now: Wi-Fi off, network cable out.","Paid, or gave card or bank details? Call your bank now, on the number on your card."],
 ["From another, clean device: change your email password first, then your bank and the rest. Turn on two-step verification.","Remove remote-control programs you didn't want (AnyDesk, TeamViewer and so on). Scam and spying check lists them.","Files locked: don't pay and don't delete anything. Try Unbrick's Unlock files page, then nomoreransom.org.","Windows: Windows Security > Virus & threat protection > Scan options > Microsoft Defender Antivirus (offline scan). It restarts the PC.","Mac: System Settings > General > Login Items & Extensions, and Device Management: remove what you don't recognise."],
 "scamcheck, shield","Money was taken: your bank first, then the police. A work computer: tell your IT team before you do anything else.")
g("cloud-sync","OneDrive or iCloud not syncing","Both","onedrive not syncing icloud drive not syncing cloud files missing sync stuck",
 ["Sync stuck","Files missing in the cloud"],
 ["Check you are signed in and have cloud storage left."],
 ["OneDrive: click the cloud icon > settings > Pause syncing, then Resume; or quit OneDrive and open it again.","iCloud: System Settings > your name > iCloud > iCloud Drive: check it's on (download files before turning it off).","Check file names for unsupported characters."],
 "backups","Files deleted in the cloud: check the online recycle bin quickly.")
g("win-start-search","Start menu or search not working","Windows","start menu not working search not working taskbar unresponsive windows key does nothing",
 ["Start won't open","Search finds nothing"],
 ["Restart Windows Explorer from Task Manager."],
 ["Right-click Start > Terminal (Admin). Run DISM /Online /Cleanup-Image /RestoreHealth, then sfc /scannow.","Install updates: Settings > Windows Update.","Create a new user to test."],
 "apps, reinstall","Still broken after a repair install.")
g("mac-app-wont-open","Mac app won't open (damaged or can't be verified)","Mac","app won't open mac can't be opened damaged unidentified developer gatekeeper could not verify",
 ["'App is damaged and can't be opened'","'Apple could not verify'"],
 ["Only open apps from makers you trust."],
 ["Re-download from the App Store or the developer's website.","If you trust it: try to open it once, then System Settings > Privacy & Security > scroll down > Open Anyway.","Update the app for the current macOS."],
 "scamcheck","The source of the app is unknown: don't open it.")
g("old-computer","Old computer no longer supported","Both","old computer unsupported windows 10 end of support can't upgrade windows 11 old mac no updates",
 ["'This PC doesn't currently meet Windows 11 requirements'","Mac no longer gets updates"],
 ["Windows: PC Health Check app. Mac: Apple menu > About This Mac."],
 ["Back up your files first, whatever you choose.","Windows 10 support ended on 14 October 2025. Home PCs can still get security fixes until October 2027: look for 'Enrol now' in Settings > Windows Update. Or upgrade to Windows 11 if the PC allows it.","Consider ChromeOS Flex or Linux for very old machines."],
 "lifesupport, secureboot","Hardware too old for any supported system.")
g("random-shutdown","Computer turns off or restarts randomly","Both","turns off randomly shuts down randomly restarts randomly power cuts out sudden shutdown mac kernel panic restarted because of a problem",
 ["Turns off without warning"],
 ["Check for overheating and try another charger."],
 ["Windows: Event Viewer > Windows Logs > System, look for Kernel-Power 41 and the events just before.","Check temperatures and clean the vents.","Test memory: Windows Memory Diagnostic; Mac Apple Diagnostics (Apple silicon: hold power, then Cmd+D at startup options; Intel: hold D at startup)."],
 "hwdetective, explain","Power supply or battery failure suspected.")
g("files-deleted","Deleted or lost files","Both","deleted files lost files disappeared vanished recover recycle bin trash emptied accidentally deleted missing documents photos gone lost document not saved unsaved",
 ["Files gone"],
 ["Stop using the computer for anything else: every new file can overwrite a deleted one.","Look in the Recycle Bin / Bin, and in the bin of your cloud storage on its website."],
 ["Found in a bin? Right-click it > Restore (Mac: Put Back).","Windows: right-click the folder it was in > Show more options > Restore previous versions.","Mac: open the folder it was in, then Time Machine in the menu bar > Browse Time Machine Backups.","Use Unbrick's Recover files page (Mac and Linux) or Deep Recovery, and save to a different drive. On most SSDs, files emptied from the bin are usually gone for good, so try backups first."],
 "deeprecover, backups","Very important files on a failing drive: "+PRO_DATA)
g("no-internet-after-reinstall","No internet after reinstalling Windows (no network driver)","Windows","no internet after reinstall fresh install no wifi driver no ethernet driver network adapter missing no network adapters other devices ethernet controller network controller code 28 can't get online to download drivers",
 ["Fresh Windows shows no Wi-Fi networks at all","Device Manager has 'Network controller' or 'Ethernet controller' under Other devices with a yellow mark"],
 ["Is Wi-Fi switched off by a key with an aerial symbol, or in the BIOS?"],
 ["Quickest: borrow a phone's internet. Android: plug it in by USB, then Settings > Network & internet > Hotspot & tethering > USB tethering. (An iPhone needs Apple's driver first, so use an Android phone or a USB Ethernet adapter.)","Now online? Settings > Windows Update > Advanced options > Optional updates installs the missing driver, or run 'Missing drivers' in Unbrick.","No phone? Run 'No internet after reinstall' in Unbrick: Check names the network chip.","On another computer, download the driver for that chip from the PC maker's support page, copy its folder to Tools/netdrivers on the stick, then press Fix.","Doing this often? python3 ScanAndFix/netdrivers-fetch.py on a computer with internet puts the common drivers on the stick, so Fix works without any of this."],
 "netdrivers, drivers","The adapter doesn't appear in Device Manager at all, even under Other devices: it may be switched off in the BIOS or faulty.")
g("laptop-dead","Laptop won't turn on at all (dead)","Both","dead laptop won't turn on beeps fans spin but no display no power no lights black screen nothing happens power button bring back to life revive macbook dell hp lenovo surface",
 ["Pressing power does nothing","Lights or fan come on but the screen stays black"],
 ["Case bulging or trackpad lifting? The battery is swollen: stop, don't charge it. Got wet? Keep it off and unplugged, and see the 'Spilled something' guide.","Any light, fan or beep means it is on and the screen is the problem: try a TV or monitor.","Try another wall socket and charge for 30 minutes."],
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
NEXT={"spill":"unplug the charger and switch the computer off now, even if it still works.",
 "hacked":"go offline now: Wi-Fi off, network cable out. Then open More tools > Scam and spying check and press Check.",
 "files-deleted":"look in the Recycle Bin (Mac: Bin). Not there? Open More tools > Deep Recovery and press Search.",
 "win-wont-boot":"on the broken PC, unplug every USB device except keyboard and mouse and start it again.",
 "mac-apple-logo":"hold the Mac's power button for 10 seconds, then start it again.",
 "mac-question-folder":"unplug everything from the Mac and wait a minute. Still there? Start with step 1.",
 "mac-login-loop":"start the Mac in Safe Mode (step 1).",
 "mac-update-stuck":"restart the Mac and try the update again.",
 "mac-app-wont-open":"download the app again from its maker's website or the App Store.",
 "activation":"open Settings > System > Activation and click Troubleshoot."}
# Guides with a step that can cost files if it goes wrong: the reminder stands above the steps, not at the end.
BACKUP=("win-bsod","win-update-stuck","mac-update-stuck","win-start-search")
OFFLINE=("win-wont-boot","mac-apple-logo","mac-question-folder","mac-login-loop")
for slug,title,os_,kw,sym,checks,fixes,tool,pro in G:
    L=[f"# {title}","",f"keywords: {kw}",f"os: {os_}",f"tool: {tool}"]+([f"next: {NEXT[slug]}"] if slug in NEXT else [])+["","## Symptoms"]+[f"- {s}" for s in sym]
    L+=["","## Quick checks"]+[f"- {s}" for s in checks]
    L+=["","## Fixes (safest first)"]+(["Copy anything you can't lose to another drive before the bigger steps.",""] if slug in BACKUP else [])+[f"{i}. {s}" for i,s in enumerate(fixes,1)]
    L+=["","## Unbrick tool"]+[f"- More tools > {T[t]}" for t in tool.split(", ")]+({"win-wont-boot":["- Can't get in at all? Start the PC from the Unbrick stick and let it check the disk. Then use More tools > Boot doctor. It can't open a disk locked with BitLocker."]}.get(slug) or (["- These only help if the Mac still starts. The stick can't repair macOS from outside: use macOS Recovery as above."] if slug in OFFLINE else []))+["","## When to stop and get a pro",f"- {pro}",""]
    open(os.path.join(OUT,slug+".md"),"w",encoding="utf-8").write("\n".join(L))
print(len(G))
