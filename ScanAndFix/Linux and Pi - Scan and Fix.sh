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

say_ ""; say_ "[4/7] Installed files that no longer match their package (wrong contents)"
if command -v debsums >/dev/null; then
  debsums -s 2>&1 | head -30 | sed 's/^/  /' | tee -a "$REPORT"
  if ask "  Reinstall the packages that own those files?"; then
    pk=$(debsums -s 2>&1 | awk '{print $NF}' | xargs -r dpkg -S 2>/dev/null | cut -d: -f1 | sort -u)
    [ -n "$pk" ] && apt-get install --reinstall -y $pk | tail -3 | tee -a "$REPORT"; fi
else say_ "  (install debsums for this check: apt install debsums)"; fi

say_ ""; say_ "[5/7] Failed services"
systemctl --failed --no-legend | sed 's/^/  /' | tee -a "$REPORT"
if [ -n "$(systemctl --failed --no-legend)" ] && ask "  Try restarting them?"; then
  systemctl --failed --no-legend | awk '{print $2=="" ? $1 : $2}' | sed 's/^●//' | xargs -r -n1 systemctl restart; say_ "  restarted"; fi

say_ ""; say_ "[6/7] Package system health"
dpkg --audit 2>&1 | head -5 | sed 's/^/  /' | tee -a "$REPORT"
if ask "  Finish any half-done installs (dpkg --configure -a; apt -f install)?"; then dpkg --configure -a; apt-get -f install -y | tail -2 | tee -a "$REPORT"; fi

say_ ""; say_ "[7/7] Virus scan (ClamAV)"
CLAM=$(command -v clamscan)
if [ -n "$CLAM" ]; then
  DB=$([ -d "$STICK/Tools/clamav-db" ] && echo "--database=$STICK/Tools/clamav-db")
  $CLAM $DB -r -i --no-summary /home /root /tmp /var/tmp /opt /usr/local 2>/dev/null | while IFS= read -r line; do
    f="${line%: *}"; sig="${line##*: }"; sig="${sig% FOUND}"
    say_ "  FOUND: $sig in $f"; bash "$STICK/ScanAndFix/quarantine.sh" "$f" "$sig" "$QDIR" "$REPORT" </dev/tty
  done
  grep -q "FOUND:" "$REPORT" || say_ "  nothing found"
else say_ "  ClamAV not installed (apt install clamav)"; fi

say_ ""; say_ "Done. Report saved to $REPORT"
[ "${MODE:-ask}" = ask ] && read -r -p "Ask an AI (Claude or ChatGPT) to help fix what was found? [y/N] " a </dev/tty && [[ $a =~ ^[yY] ]] && bash "$STICK/ScanAndFix/ai-help.sh" "$REPORT"
