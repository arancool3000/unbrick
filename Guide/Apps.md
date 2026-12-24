# Everyday app repairs

`ScanAndFix/fixers/apps/` fixes the everyday things that stop a computer being useful: a hijacked browser, updates that
won't install, a stuck printer, no sound, Wi-Fi or Bluetooth gone, search not finding anything, Explorer, Finder or the
Dock crashing, wrong icons, a slow start-up and a wrong clock. Each repair checks first, fixes only what is actually
broken, then checks again. Nothing is downloaded; it works offline (only the clock check asks a web server for the time).

| | Windows | Mac | Linux / Raspberry Pi |
|---|---|---|---|
| Browsers | Chrome, Edge, Brave, Firefox: hijacked home page or search, extensions that take over search, damaged settings, rules that force a home page or search engine (registry and local Group Policy) | Chrome, Edge, Brave, Firefox, Safari home page; configuration profiles are reported | Chrome, Chromium, Edge, Brave, Firefox; policy files in `/etc` |
| Proxy | dead or unknown proxy, proxy scripts, WinHTTP | each network service | `/etc/environment`, `profile.d`, apt, GNOME |
| Updates and apps | Windows Update reset (folders renamed, not deleted), Microsoft Store and built-in apps re-registered; Office: crashing add-in switched off, Quick Repair. Only if you ask for it, because they are slow or need care: DISM clean-up (`-Force update`) and rebuilding Outlook's mail cache | | |
| Printers | spooler restarted, stuck jobs moved off the queue | stuck jobs saved then cleared, paused printers resumed | same as Mac (CUPS) |
| Sound | services, no output chosen, driver error | the Mac's sound service | PipeWire / PulseAudio, no output chosen |
| Bluetooth, Wi-Fi | driver errors, services, adapter switched off; forget and re-join a saved network (password kept) | restart Bluetooth, Wi-Fi on / off-and-on (saved networks untouched) | BlueZ, NetworkManager, re-join a saved network (never forgotten) |
| Search | Windows Search index rebuilt | Spotlight rebuilt | GNOME (Tracker/LocalSearch) or KDE (Baloo) |
| Explorer, Finder, Dock, icons | crash count, third-party Explorer add-on blocked, icon and thumbnail caches | damaged Dock/Finder settings, icon caches, Quick Look thumbnails | desktop crashes, icon theme caches, failed thumbnails |
| Slow start-up | measured with Windows' own boot timings and each program's CPU/disk use; up to 3 heavy ones switched off like Task Manager does | launch items ranked by measured CPU and memory; up to 3 switched off with `launchctl disable` | `systemd-analyze`; waiting for the network or a modem switched off |
| Clock | automatic time on, resync, set from internet time if far off | same | same |

Things it never switches off on its own: security software, sound, touchpad and graphics helpers, cloud sync, password
managers, VPNs, backups and updaters.

Things it only points out, because someone may have done them on purpose: sound that is muted or at zero, Windows Update
or printing that is switched off, and browser extensions or a proxy forced by a rule (parental controls, antivirus,
schools and work do that). Adware does it too, so if none of those fit, run the virus scan.

## Run it

In the app: **More tools > Everyday fixes**. It is separate from **Repair** on the home screen, so run it as well if an app is misbehaving. By hand, from the stick:

```
Windows (as administrator):  powershell -NoProfile -ExecutionPolicy Bypass -File ScanAndFix\fixers\apps\apps-windows.ps1
Mac:                         sudo bash ScanAndFix/fixers/apps/apps-mac.sh
Linux / Pi:                  sudo bash ScanAndFix/fixers/apps/apps-linux.sh
```

Add `scan` (Windows: `-Mode scan`) to only look, or `ask` to be asked before each fix. `--only printers,audio` limits
the run; `--force iconcache` runs a repair even when nothing was detected (for example when icons look wrong).

## Undo

Every change is written down before it is made. Files are moved to `Quarantine/apps/<run>/files/`, big system folders
(Windows Update, the search index, Outlook's mail cache) are renamed in place, and registry values, services and
settings are saved first. Browser profiles are copied to the stick (without caches) before the reset. To put
everything back, press **Undo** on the card, or run:

```
Windows:  ...\apps-windows.ps1 -Undo last
Mac:      sudo bash ScanAndFix/fixers/apps/apps-mac.sh undo last
Linux:    sudo bash ScanAndFix/fixers/apps/apps-linux.sh undo last
```

`list` (Windows: `-List`) shows every run that can be undone.

The safety net holds when things go wrong half way:

- Moving to the stick is copy first, then remove: a full stick or a power cut during a move leaves the original
  where it was (a half copy is named `.part` and undo never puts it back).
- Nothing is changed unless its undo line could be written first; a full or read-only stick means the repair is
  reported but not made.
- Undo restores permissions inside folders too (the stick's exFAT doesn't keep them), and it can be run again: if a
  step failed (for example a printer that is gone), running the same undo later retries only what is left, and a
  saved print job is never printed twice.
- A stuck print job that can't be saved to the stick first is left in the queue, never cancelled.

## Good to know

- A browser that is open is never touched: close it and run again. After a reset, extensions are off and you sign in
  to the browser again; bookmarks, saved passwords, history and cookies stay.
- On a computer run by a company or school (domain, Azure AD or MDM), browser policies and proxies are reported, not
  removed.
- Spotlight and Windows' component clean-up can't be undone in the usual sense: they rebuild from your files or remove
  only leftover copies of old updates (installed updates can still be uninstalled).
- The Mac browser check needs Python 3 (`xcode-select --install`); without it the proxy and configuration-profile checks still run.
