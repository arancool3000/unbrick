# Disk guard and Emergency grab

Repairs like DISM, sfc, chkdsk and fsck write a lot to the disk. On a disk that is dying, that can be what
finishes it off. So before any heavy repair, Unbrick asks the disk how it is.

## The check

`python3 ScanAndFix/diskguard.py check` grades every drive the computer uses:

In the app it is **More tools > Disk health**, and **Copy my files off** is the emergency grab below.

| Verdict | What it means | What happens |
|---|---|---|
| healthy | nothing worrying | repairs go ahead |
| worn | old, or a few areas already replaced | repairs go ahead; back up soon |
| failing | areas it can't read, data errors, or its own self-check says so | heavy repairs are **paused** |
| can't tell | the drive wouldn't answer | repairs can go ahead; keep a backup |

It looks at the drive's own health report (SMART, or NVMe health for SSDs), at the system log for read errors,
and, for drives that don't report health (SD cards, USB sticks), at a short read test. Data-transfer (CRC)
errors point at a loose or poor cable rather than the drive; if they are happening right now, repairs are paused
until the cable is reseated or replaced.

The full health report needs a small program called `smartctl` (smartmontools). It is used if the computer has it, or if
it was put on the stick with `build-smartmontools.sh`; the phone download doesn't include it. Without it, Unbrick uses
what the system itself reports, which is less detailed, so "nothing worrying" is not a promise.

## Emergency grab

When a drive is failing, Unbrick counts down and then copies your files to the stick (or to another plugged-in
drive with more room), into `Rescued/<computer>/`:

1. browser bookmarks and saved-password files (Chrome, Edge, Brave, Vivaldi, Firefox, Safari)
2. then Documents, Desktop, Pictures, Videos, Downloads and email (Thunderbird, Outlook .pst, Apple Mail,
   Evolution), newest and smallest first, so the most files are safe soonest

Nothing on the failing drive is changed. A file the drive can't read is skipped; a file the drive doesn't answer
for within 10 seconds is skipped too and never retried, so the drive isn't hammered. The readable start of a
big damaged file is kept as `.partial`. `manifest.jsonl` and `SHA256SUMS` list every file and its fingerprint.
Run it again to continue where it stopped.

The copy includes your browsers' password files. Keep the stick safe and delete the copy once your files are back.

## A full copy (image)

If another drive has room for the whole failing drive, Unbrick offers a full copy (`diskguard.py image <drive>`),
using GNU ddrescue when it is there (Linux rescue system) or its own copier. It copies what reads easily first,
jumps over bad areas, and comes back for them later. Repairs and recovery are then done on the copy.

## When you want to repair anyway

Once you have your files, `python3 ScanAndFix/diskguard.py allow` lets repairs run on the failing drive. If another drive
starts failing, repairs are paused again.
