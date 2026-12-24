# Undo the last change

"It worked yesterday." Most of the time something changed: an update, a new driver, a program, a start-up item.
This tool lists what changed, finds when the problems began, says it in one sentence, and puts back the change
that started them. Most of what it does can be reversed with one command. Two things can't: a Windows update it
removed (Windows Update offers it again) and a System Restore.

> Yesterday at 18:02 Windows installed the update KB5048667, and the PC started crashing (blue screen)
> 10 minutes later. Still happening (last 30 minutes ago).

## Run it

In the app: **More tools > Undo the last change**. **Check** only looks. **Fix** puts the change back. **Undo** reverses
what Fix did. From a terminal:

| System | Automatic | Look only | Put back what it did |
|---|---|---|---|
| Linux, Raspberry Pi | `sudo bash ScanAndFix/fixers/undo/undo-linux.sh` | `bash ... undo-linux.sh list` | `... undo-linux.sh undo` |
| Mac | `sudo bash ScanAndFix/fixers/undo/undo-mac.sh` | `bash ... undo-mac.sh list` | `... undo-mac.sh undo` |
| Windows (also Windows PE) | `powershell -ExecutionPolicy Bypass -File ScanAndFix\fixers\undo\undo.ps1` | `... undo.ps1 list` | `... undo.ps1 undo` |

`history` shows everything it has done on that computer. `--days N` (`-Days N` on Windows) looks further back (default 7).

## How it decides

1. It reads what changed: Linux package logs (apt/dpkg), new start-up files and `/etc` changes; the Mac's install
   history, new apps, start-up items, extensions and profiles; Windows updates, drivers (`setupapi.dev.log`),
   new services and programs.
2. It reads when problems began: failing services, crashing programs, kernel crashes and sudden restarts (Linux journal),
   crash and panic reports (Mac), blue screens, unexpected restarts, app and service crashes (Windows event logs).
3. A problem is blamed on the newest change in the 2 days before it **first** happened. A problem that was already
   there before is never blamed.
4. It only acts by itself when the link is clear and the problem is still happening: the whole system began crashing
   after the change, or the thing that fails is the thing that changed (or a service fails repeatedly within 2 hours of
   an update). Anything weaker is reported with the exact command to undo it by hand.

## What it can put back

| | Linux / Pi | Mac | Windows |
|---|---|---|---|
| Updates | packages back to the earlier version, then held | Time Machine snapshot guidance | uninstall the update (restore point first), pause updates 7 days |
| Drivers / kernel | previous kernel at start-up (GRUB); on a Pi, `os_prefix` to a kept copy; Pi firmware | move a kernel extension aside (by hand) | remove the newer driver, Windows falls back to the old one |
| Start-up items | (listed) | moved aside | new services stopped from starting |
| Settings | `/etc` from etckeeper or an Unbrick undo point (`etc --apply`) | | System Restore (`restore-points`, `restore N`) |
| Whole system | Timeshift / Snapper (`snapshots --apply ID`) | Time Machine | System Restore; `revert-pending` from Windows PE |

Earlier Linux package versions come from, in order: the computer's own package cache, the stick
(`Prepared/*/debs`, made by prepare.sh), then only official sources: the system's own apt sources (signed) and
snapshot.debian.org (SHA-1 of the file checked) for Debian and 64-bit Raspberry Pi OS.

## The safety net

- Before anything changes, an entry goes into `Undo/last-change/<computer id>/log.jsonl` on the stick (and a copy on
  the computer). The computer id is a hash, not its name.
- Linux: the installed version of every package is rebuilt into a `.deb` on the stick first, so undo works offline.
  GRUB and Pi `config.txt` are copied first. Windows: drivers are exported to the stick first; service settings are logged.
- Nothing is deleted. Moved files go to a `Quarantine` folder on the same disk (owners and permissions survive) with a
  `RESTORE.txt`; a copy of the restore lines goes to `Quarantine/undo-<id>/` on the stick.
- Running it again does not undo more: things already undone stay blamed on the same change and are skipped.

## Limits

- Ubuntu's archive keeps only the release and the latest update of a package; without a cached or stored copy, an
  older middle version may not be available. Run `prepare.sh` on a healthy computer to keep copies.
- New packages, programs and Mac apps are not removed automatically (`rollback N --include-new` does it on Linux).
- A kernel switch and an update removal need a restart. macOS updates can't be removed one by one.
- Windows quality updates marked permanent can't be uninstalled; System Restore is offered instead.
- Mac sudden power-offs aren't detected (no quick, reliable trace); panics and crash reports are.
