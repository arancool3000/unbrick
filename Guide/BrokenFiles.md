# Repair broken files

`ScanAndFix/fixers/brokenfiles/fixfile.py` repairs files that are still there but won't open: a document
that Word calls corrupt, a photo that stops halfway, a video from a camera whose battery died, a database an
app can't read. In the app: **More tools > Repair broken files**, with **Check**, **Fix** and **Undo**. (For files that were **deleted**, use Deep Recovery / `recover.sh` instead.)

```
python3 ScanAndFix/fixers/brokenfiles/fixfile.py "Documents/report.docx"     one file
python3 ScanAndFix/fixers/brokenfiles/fixfile.py "Pictures/Holiday"           a whole folder
python3 ScanAndFix/fixers/brokenfiles/fixfile.py --check "Documents"          only say what's damaged
python3 ScanAndFix/fixers/brokenfiles/fixfile.py --undo                       take the last repaired copies away
```
Windows: `powershell -ExecutionPolicy Bypass -File ScanAndFix\fixers\brokenfiles\fixfile.ps1 <file>` (uses the
stick's own Python).

## Safe by design
- The original is **only read, never changed**. The result is written next to it as `<name> (repaired).<ext>`
  (or into `--out <folder>`, or onto the stick if the folder is read-only).
- Every file it creates is listed in `Reports/brokenfiles-undo.jsonl` on the stick **before** it is written, so
  even a power cut or a killed run leaves nothing the undo can't find. If the stick is full or write-protected the
  list can't be kept, and then nothing is written at all. `--undo` moves the last run's copies (or `--undo all`),
  plus any half-written `.part` left by a killed run, into `Quarantine/brokenfiles-undo-<time>/` with a
  `restore-log.jsonl`; nothing is deleted. `--restore <that folder>` puts them back (and `--undo` takes them away again).
- Nothing is written inside a photo library (Photos, iPhoto, Lightroom): those copies go to the stick.
- Running it twice does nothing new: a file that already has a repaired copy from an earlier run is skipped
  (`--force` repairs it again). This also holds for read-only disks, whose copies go to the stick.
- Stopping it (Ctrl+C, closing the window) cleans up the half-written result; any file name works (tabs, line
  breaks, emoji, very long names are shortened to fit).
- The type is read from the file's contents, not its name, so a renamed or extension-less file still works.
- It tells you in plain words how much was saved ("Saved the top 62% of the photo", "14 of 20 pages",
  "1,203 rows in 4 tables"). It only says FIXED when the whole file came back; a part-saved file is a WARNING that says
  what is missing. A file that is 0 bytes or all zeros is reported as not repairable, with a pointer
  to Deep Recovery: the data is no longer in it.

## What it repairs
| File | What goes wrong | What it does |
|---|---|---|
| Word, Excel, PowerPoint (docx/xlsx/pptx), OpenDocument, EPUB | cut-off copy, damaged bytes, lost zip index | reads every part from its own header, keeps the good ones, closes damaged text cleanly at the last whole paragraph / row / slide shape, fixes the package's lists and links (adds a plain slide layout if the original was lost), and saves the readable text to a `.txt` as well |
| ZIP | cut off, damaged entries | new zip with every intact file, plus the readable start of damaged ones as `... (partial)` |
| 7z, RAR | damaged or cut off | extracts what the archive tool can; a 7z whose file list (stored at the end) is lost is unpacked anyway and photos/PDFs/documents inside are pulled out |
| PDF | cut off, broken index, damaged pages | qpdf if present; otherwise rebuilds the index from the objects themselves, unpacks object streams, keeps the readable start of damaged pages, rebuilds a lost page list |
| JPEG | cut off, damaged middle, smashed header | closes the picture properly (the visible part opens); rebuilds a header from surviving tables, a good photo from the same camera (`--ref`, or found in the same folder) or the JPEG standard tables |
| PNG | wrong checksums, cut off, bad signature | recomputes checksums and keeps every complete row |
| MP4 / MOV | recording stopped suddenly (no index) | with **untrunc** on the stick: picture and sound from a good video by the same camera (`--ref` or one in the same folder). Without untrunc: the picture alone, with the correct frame order |
| MP4 / MOV | cut-off copy or download | trims the index to the frames really in the file |
| MP3 | damaged stretches, cut off, bad tag | keeps every intact frame, fixes the stored length |
| WAV | recorder crashed (header says 0 bytes), cut off, header lost | rewrites the header from the real sound data |
| SQLite | damaged pages or header | SQLite's own `.recover` if the sqlite3 program is there, otherwise a page-by-page rescue; rows whose table is unknown go to `lost_and_found` |
| Text | mixed encodings, "CafÃ©" accents, zero blocks after a crash | one clean UTF-8 copy |

## Helper programs (optional)
Everything works with Python's standard library. These make some repairs better; each comes only from its
official project and is checked against a fingerprint:
- **untrunc** (videos with sound): `bash ScanAndFix/fixers/brokenfiles/build-untrunc.sh` builds it for Linux/Pi from
  its official source and a pinned FFmpeg into `Tools/Linux/untrunc/<arch>/` (about 10 MB each). Windows: official
  build from github.com/anthwlock/untrunc/releases into `Tools/Windows/untrunc/`. Mac: `brew install ffmpeg` and
  build it as its README says, or use a Linux/Windows computer.
- **qpdf**, **7-Zip** (`7zz`/`7z`), **sqlite3**: used from `Tools/<system>/` or the computer when present.

## Limits
- Photos and videos are checked by their structure, not looked at: a small damaged patch inside a photo can still pass
  as "No damage found", and a video is checked by its index and length only.
- Data that is not in the file any more can't be brought back: a document cut at 50% keeps the first half.
- Deflate (zip) compression can't restart after damage, so text after a damaged spot inside one part is lost.
- A video without its index needs a good video from the **same camera with the same settings**.
- Without untrunc, rebuilt videos have no sound, and H.265 videos may play out of order.
- Password-protected files are copied as they are; they can't be checked without the password.
- The automatic scan skips text files and databases (odd encodings are often on purpose) and files over 2 GB
  except videos.
- A user's own file whose name already ends in "(repaired)" is never checked by a folder scan (only when named directly).
- Safety checks: `python3 ScanAndFix/fixers/brokenfiles/tests/adversarial.py` (run twice, undo/restore exactness,
  odd names, read-only folder and stick, Ctrl+C / kill mid-repair, damaged undo log).
