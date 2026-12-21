# Chromebooks

Chromebooks can't boot the stick (ChromeOS only boots its own signed system), so repairs use ChromeOS's own tools.
The stick still helps through the Linux environment and by storing recovery media.

| Problem | Fix |
|---|---|
| Slow, crashing, broken apps or extensions | Settings > Advanced > Reset settings, then remove extensions you don't recognise |
| Fake "virus" pop-ups | Settings > Privacy and security > Site settings > Notifications: remove the sites (they're website notifications, not a virus) |
| Forgot the password, or want it like new | **Powerwash** (erases local files): Settings > Reset settings > Powerwash, or Ctrl+Alt+Shift+R on the sign-in screen. The owner's Google account is still needed afterwards |
| "ChromeOS is missing or damaged" | **Recovery**: on another computer, open the *Chromebook Recovery Utility* (Chrome Web Store) and write a recovery image onto a USB stick (8 GB+). On the Chromebook press Esc + Refresh + Power and insert it |
| Disk or file problems inside Linux (Crostini) | Copy this stick's `ScanAndFix` folder into "Linux files" and run `bash "Linux and Pi - Scan and Fix.sh"` in the Terminal app |
| Lost files | Files saved in Google Drive have version history (right-click > Manage versions). Local Downloads aren't recoverable after a Powerwash |

Tip: keep a recovery USB for your exact model in a drawer. The Recovery Utility needs the model name shown on the recovery screen.

## Unbrick's Chromebook tool (More tools > Chromebooks)
- **Check** with a model name or the code from the recovery screen: shows the matching model from Google's official recovery list and until when it gets updates.
- **Fix**: downloads that model's official recovery image and checks it against Google's fingerprint. Write it to a separate stick with `chromeos.py make "<code>" --drive <stick> --confirm <name>`, or with Google's Chromebook Recovery Utility.
- With no model typed, it shows the guide: Recovery keys, Powerwash, fixing Linux apps, and ChromeOS Flex for old PCs and Macs.
