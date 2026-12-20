#!/bin/bash
# Prepare this computer (Linux, Raspberry Pi) while it is HEALTHY, so a later disaster can be undone
# even with no internet. Like installing printer drivers once so next time just works.
#   sudo bash prepare.sh
# Stores on the stick, under Prepared/<computer>/:
#   1. a copy of every installed software package -> reinstall any broken program offline
#   2. the disk layout and the boot files           -> rebuild a computer that won't start
#   3. repair data for the user's files and settings -> heal scrambled files offline (Protect)
#   4. fresh virus definitions
# Nothing on the computer is changed except a small marker file saying when it was prepared.
[ "$(id -u)" = 0 ] || exec sudo MODE="${MODE:-ask}" bash "$0" "$@"
STICK="$(cd "$(dirname "$0")/.." && pwd)"; HOST=$(hostname); P="$STICK/Prepared/$HOST"; mkdir -p "$P"
say_() { echo "$*"; }
free_mb() { df -Pm "$STICK" | awk 'NR==2{print $4}'; }

say_ "[1/4] Software packages (for offline reinstall)"
if command -v apt-get >/dev/null && ping -c1 -W3 1.1.1.1 >/dev/null 2>&1; then
  mkdir -p "$P/debs"; cd "$P/debs"
  pk=$(dpkg-query -W -f='${db:Status-Abbrev} ${binary:Package}=${Version}\n' | awk '$1=="ii"{print $2}')
  need=$(apt-get --print-uris download $pk 2>/dev/null | awk "{s+=\$3} END{print int(s/1048576)}")
  have=$(free_mb)
  say_ "  $(echo "$pk" | wc -l) packages, about ${need} MB; ${have} MB free on the stick"
  if [ "${need:-0}" -lt "$((have - 500))" ]; then
    apt-get download $pk >/dev/null 2>&1   # already-stored versions are skipped
    say_ "  stored $(ls *.deb 2>/dev/null | wc -l) packages ($(du -sh . | cut -f1))"
  else say_ "  WARNING: not enough room on the stick for every package; storing the core system only"
    apt-get download $(dpkg-query -W -f='${binary:Package} ${Priority}\n' | awk '$2=="required"||$2=="important"{print $1}') >/dev/null 2>&1; fi
  cd - >/dev/null
else say_ "  skipped: needs the internet (or not a Debian-family system)"; fi

say_ "[2/4] Disk layout and boot files (for a computer that won't start)"
ROOTDISK=/dev/$(lsblk -no PKNAME "$(findmnt -no SOURCE /)" | head -1)
sfdisk -d "$ROOTDISK" > "$P/disk-layout.sfdisk" 2>/dev/null && say_ "  disk layout of $ROOTDISK saved"
for b in /boot/firmware /boot/efi /boot; do
  if mountpoint -q "$b" || [ "$b" = /boot ]; then
    tar -C "$b" -czf "$P/boot-$(echo $b | tr / _).tar.gz" . 2>/dev/null && say_ "  boot files from $b saved ($(du -sh "$P/boot-$(echo $b | tr / _).tar.gz" | cut -f1))"; fi
done
cp /etc/fstab "$P/" 2>/dev/null
dpkg --get-selections > "$P/package-list.txt" 2>/dev/null

say_ "[3/4] Repair data for personal files and settings (Protect)"
for d in /etc $(getent passwd | awk -F: '$3>=500 && $3<60000 && $6 ~ /^\/home/ {print $6}'); do
  [ -d "$d" ] || continue
  sz=$(du -sm "$d" 2>/dev/null | cut -f1)
  if [ "${sz:-0}" -lt 4000 ]; then bash "$STICK/ScanAndFix/protect-heal.sh" protect "$d" 2>&1 | tail -1 | sed "s#^#  $d: #"
  else say_ "  $d is ${sz} MB: too big to protect automatically (use Protect on its important folders)"; fi
done

say_ "[4/4] Virus definitions and reference files"
python3 "$STICK/ScanAndFix/canary.py" "$STICK"
FC=$(command -v freshclam || echo "$STICK/Tools/Linux/clamav-$(uname -m)/bin/freshclam")
if [ -x "$FC" ] && ping -c1 -W3 1.1.1.1 >/dev/null 2>&1; then
  printf 'DatabaseDirectory %s\nDatabaseMirror database.clamav.net\n' "$STICK/Tools/clamav-db" > /tmp/unbrick-fc.conf
  LD_LIBRARY_PATH="$(dirname "$FC")/../lib" "$FC" --config-file=/tmp/unbrick-fc.conf --quiet && say_ "  definitions up to date"
else say_ "  skipped: needs the internet"; fi

date '+%F %T' > /var/lib/unbrick-prepared 2>/dev/null; date '+%F %T' > "$P/prepared-on.txt"
say_ ""; say_ "This computer is prepared. Stored on the stick: $(du -sh "$P" | cut -f1)"
