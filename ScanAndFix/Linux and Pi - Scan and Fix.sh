#!/bin/bash
# Scan and repair a Linux PC or Raspberry Pi:  sudo bash "Linux and Pi - Scan and Fix.sh"
# Also checks for a common SD card fault: files that silently hold the wrong contents.
[ "$(id -u)" = 0 ] || exec sudo MODE="${MODE:-ask}" bash "$0" "$@"
STICK="$(cd "$(dirname "$0")/.." && pwd)"
STAMP=$(date +%F_%H%M); HOST=$(hostname)
REPORT="$STICK/Reports/$HOST-$STAMP.txt"; QDIR="$STICK/Quarantine/$HOST-$STAMP"
mkdir -p "$STICK/Reports" "$QDIR"
say_() { echo "$*" | tee -a "$REPORT"; }
ask() {   # MODE=auto: yes to safe fixes. MODE=scan: change nothing. Otherwise ask.
  case "${MODE:-ask}" in
    auto) echo "$1 -> yes (automatic)" | tee -a "$REPORT"; return 0;;
    scan) echo "$1 -> skipped (scan only)" | tee -a "$REPORT"; return 1;;
  esac
  read -r -p "$1 [y/N] " a </dev/tty; [[ $a =~ ^[yY] ]]; }

say_ "=== Scan & Fix: $HOST, $(date) ==="
say_ ""; say_ "[1/7] Disks and free space"
lsblk -o NAME,SIZE,FSTYPE,MOUNTPOINT | sed 's/^/  /' | tee -a "$REPORT"
df -h -x tmpfs -x devtmpfs | sed 's/^/  /' | tee -a "$REPORT"
command -v smartctl >/dev/null && for d in $(lsblk -dn -o NAME -e7); do say_ "  /dev/$d: $(smartctl -H /dev/$d 2>/dev/null | grep -i result || echo 'no SMART (normal for SD cards)')"; done

say_ ""; say_ "[2/7] Power (Raspberry Pi)"
if command -v vcgencmd >/dev/null; then
  t=$(vcgencmd get_throttled); say_ "  $t"
  [ "$t" != "throttled=0x0" ] && say_ "  WARNING: under-voltage or overheating has happened. Check the power supply and cables."
  say_ "  temperature: $(vcgencmd measure_temp)"
else say_ "  not a Pi"; fi

say_ ""; say_ "[3/7] File system errors in the kernel log"
dmesg 2>/dev/null | grep -i -E "ext4-fs error|i/o error|mmc.*(error|timeout)|corrupt" | tail -10 | sed 's/^/  /' | tee -a "$REPORT"
# repair every damaged file system that isn't in use (the running system's own disk is checked at next boot)
for d in $(dmesg 2>/dev/null | grep -o -i -E "ext[234]-fs error \(device [a-z0-9]+\)" | grep -o -E "device [a-z0-9]+" | awk '{print $2}' | sort -u); do
  dev=/dev/$d; [ -b "$dev" ] || continue
  if findmnt -n -S "$dev" -o TARGET | grep -q -x /; then
    touch /forcefsck 2>/dev/null; say_ "  $dev is the running system: full check scheduled for the next restart"; continue; fi
  if ask "  Repair the file system on $dev?"; then
    mp=$(findmnt -n -S "$dev" -o TARGET); [ -n "$mp" ] && umount "$dev"
    e2fsck -f -y "$dev" > /tmp/fsck.$d 2>&1; rc=$?
    [ $rc -le 2 ] && say_ "  $dev repaired" || say_ "  $dev: repair incomplete (code $rc). Copy it with ddrescue before trying more."
    tail -3 /tmp/fsck.$d | sed 's/^/    /' | tee -a "$REPORT"
    [ -n "$mp" ] && mount "$dev" "$mp" 2>/dev/null && say_ "  remounted at $mp"
  fi
done

say_ ""; say_ "[4/7] Installed files that no longer match their package (wrong contents)"
if command -v debsums >/dev/null; then
  debsums -s 2>&1 | head -30 | sed 's/^/  /' | tee -a "$REPORT"
  if ask "  Reinstall the packages that own those files?"; then
    # debsums says "(from PKG package)"; for plain file paths, ask dpkg who owns them
    pk=$( { debsums -s 2>&1 | grep -o -E '\(from [^ ]+ package\)' | awk '{print $2}';
            debsums -s 2>&1 | grep -o -E '^/[^ ]+' | xargs -r dpkg -S 2>/dev/null | cut -d: -f1; } | sort -u)
    if [ -n "$pk" ]; then
      say_ "  reinstalling: $pk"
      apt-get install --reinstall -y $pk 2>&1 | tail -2 | tee -a "$REPORT"
      left=$(debsums -s 2>&1 | wc -l); [ "$left" -eq 0 ] && say_ "  all system files match their packages again" || say_ "  $left files still differ (offline? apt needs the internet or a package cache)"
    fi
  fi
else say_ "  (install debsums for this check: apt install debsums)"; fi

say_ ""; say_ "[5/7] Failed services"
systemctl --failed --no-legend | sed 's/^/  /' | tee -a "$REPORT"
if [ -n "$(systemctl --failed --no-legend)" ] && ask "  Try restarting them?"; then
  for u in $(systemctl --failed --no-legend --plain | awk '{print $1}'); do
    systemctl reset-failed "$u"; systemctl restart "$u" 2>/dev/null; sleep 2
    if systemctl is-active -q "$u"; then say_ "  $u: running again"
    else say_ "  $u: still failing. Its last log lines:"; journalctl -u "$u" -n 4 --no-pager 2>/dev/null | sed 's/^/    /' | tee -a "$REPORT"
      if ask "  Disable $u so it stops failing at every startup?"; then systemctl disable "$u" 2>/dev/null; systemctl reset-failed "$u"; say_ "  $u disabled (re-enable: systemctl enable $u)"; fi
    fi
  done; fi

say_ ""; say_ "[6/7] Package system health"
dpkg --audit 2>&1 | head -5 | sed 's/^/  /' | tee -a "$REPORT"
if ask "  Finish any half-done installs (dpkg --configure -a; apt -f install)?"; then dpkg --configure -a; apt-get -f install -y | tail -2 | tee -a "$REPORT"; fi

say_ ""; say_ "[7/7] Virus scan (ClamAV)"
CLAM=$(command -v clamscan)
if [ -n "$CLAM" ]; then
  DB=$([ -d "$STICK/Tools/clamav-db" ] && echo "--database=$STICK/Tools/clamav-db")
  $CLAM $DB -r -i --no-summary /home /root /tmp /var/tmp /opt /usr/local 2>/dev/null | while IFS= read -r line; do
    f="${line%: *}"; sig="${line##*: }"; sig="${sig% FOUND}"
    say_ "  FOUND: $sig in $f"; if [ -t 0 ] || [ -r /dev/tty -a "${MODE:-ask}" = ask ]; then bash "$STICK/ScanAndFix/quarantine.sh" "$f" "$sig" "$QDIR" "$REPORT" </dev/tty; else bash "$STICK/ScanAndFix/quarantine.sh" "$f" "$sig" "$QDIR" "$REPORT" </dev/null; fi
  done
  grep -q "FOUND:" "$REPORT" || say_ "  nothing found"
else say_ "  ClamAV not installed (apt install clamav)"; fi

say_ ""; say_ "Done. Report saved to $REPORT"
[ "${MODE:-ask}" = ask ] && read -r -p "Ask an AI (Claude or ChatGPT) to help fix what was found? [y/N] " a </dev/tty && [[ $a =~ ^[yY] ]] && bash "$STICK/ScanAndFix/ai-help.sh" "$REPORT"
