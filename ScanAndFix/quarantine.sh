#!/bin/bash
# Quarantine one flagged file (Mac and Linux): analyse it, lock it in an encrypted zip
# (password: infected) so it can't run, then delete the original only if you say so.
f="$1"; sig="$2"; QDIR="$3"; REPORT="$4"
say_() { echo "$*" | tee -a "$REPORT"; }
# the technical details always go in the report; on screen only when somebody is asked to decide
note_() { if [ "${MODE:-ask}" = ask ]; then say_ "$*"; else echo "$*" >> "$REPORT"; fi; } 2>/dev/null
[ -f "$f" ] || { say_ "    (file already gone)"; exit 0; }
hash=$(shasum -a 256 "$f" 2>/dev/null || sha256sum "$f"); hash=${hash%% *}
note_ "    analysis: $(file -b "$f" | cut -c1-80)"
note_ "    size $(wc -c < "$f" | tr -d ' ') bytes, SHA256 $hash"
note_ "    modified $(date -r "$f" 2>/dev/null)"
command -v codesign >/dev/null && note_ "    signature: $(codesign -dv "$f" 2>&1 | grep -E 'Authority=' | head -1 || echo none)"
say_ "    look it up: https://www.virustotal.com/gui/file/$hash"
[ "${MODE:-ask}" = scan ] && { say_ "    (scan only: left in place)"; exit 0; }
keep() { say_ "    WARNING $1, so the original was left in place"; exit 1; }
sha() { shasum -a 256 2>/dev/null || sha256sum; }
unlock_() { if command -v unzip >/dev/null; then unzip -p -P infected "$1" 2>/dev/null </dev/null
  else python3 -c 'import sys,zipfile,shutil; z=zipfile.ZipFile(sys.argv[1]); shutil.copyfileobj(z.open(z.namelist()[0],pwd=b"infected"),sys.stdout.buffer)' "$1" 2>/dev/null; fi; }
if [ "${MODE:-ask}" = auto ]; then
  # one bad message doesn't make the rest of a mailbox (or a whole disk image) worth losing; a guess isn't enough either
  # (malware is also sent as a small disk image: those are treated like any other file)
  low=$(printf '%s' "$f" | tr 'A-Z' 'a-z'); case "$low" in *.vhd|*.vhdx|*.vmdk|*.vdi|*.qcow2) [ "$(wc -c < "$f" | tr -d ' ')" -lt 104857600 ] && low=small;; esac
  case "$low" in
    *.pst|*.ost|*.mbox|*.mbx|*.vhd|*.vhdx|*.vmdk|*.vdi|*.qcow2|*thunderbird/*/mail/*|*thunderbird/*/imapmail/*|/var/mail/*|/var/spool/mail/*)
      say_ "    this is a mailbox or a disk image, so it was left in place: delete the bad message or file from inside it"; exit 0;; esac
  case "$sig" in Heuristics.*|PUA.*) say_ "    left in place: this is only a guess by the scanner. Look it up, or run again in ask mode to remove it"; exit 0;; esac
fi
[ "${#hash}" = 64 ] || keep "the file could not be read"
case "$f" in /*) ;; *) f="$PWD/$f";; esac
mkdir -p "$QDIR" 2>/dev/null
Z="$QDIR/${hash:0:16}.zip"; n=2; while [ -e "$Z" ]; do Z="$QDIR/${hash:0:16}-$n.zip"; n=$((n+1)); done   # the same virus found twice: one zip each
command -v zip >/dev/null || keep "a safe copy needs the 'zip' program, which isn't on this computer"
zip -q -j -P infected "$Z" "$f" </dev/null || { rm -f "$Z"; keep "no safe copy could be made (is the stick full or read-only?)"; }
# read the copy back and compare it before anything is removed
back=$(unlock_ "$Z" | sha); back=${back%% *}
[ "$back" = "$hash" ] || { rm -f "$Z"; keep "the safe copy could not be checked"; }
own=$(stat -c '%u:%g %a' "$f" 2>/dev/null || stat -f '%u:%g %Lp' "$f" 2>/dev/null)
printf '%s  <-  %s   (%s; owner and mode %s; zip password: infected)\n' "$f" "${Z##*/}" "$sig" "$own" >> "$QDIR/RESTORE.txt" 2>/dev/null
say_ "    locked in quarantine: $Z"
if [ "${MODE:-ask}" = auto ]; then a=y
else read -r -p "    Delete the original now? [y/N] " a; fi
if [[ ! $a =~ ^[yY] ]]; then say_ "    original left in place"
elif rm -f "$f" 2>/dev/null && [ ! -e "$f" ]; then say_ "    original removed (the safe copy is in quarantine; RESTORE.txt there says where it came from)"
else say_ "    WARNING the original could not be removed: $f"; exit 1; fi
