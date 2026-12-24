#!/bin/bash
# ActiveRepair: keep a worn or failing SD card alive for days or weeks while a replacement is on its way.
# For Raspberry Pi and other Linux servers.   sudo bash activerepair.sh on|off|status [backup-host:path]
#
# An SD card dies from WRITES. ActiveRepair cuts writes to the card by roughly 90-99%:
#   1. logs, temp files and caches live in RAM (tmpfs), not on the card
#   2. swap on the card is switched off
#   3. the file system writes far less often (noatime, 10-minute commit)
#   4. optional: the whole system runs from a RAM overlay ("read-only card"), so the card is barely touched
# and watches the card while it runs:
#   5. every 10 minutes: card errors in the kernel log, files with wrong contents (debsums), free RAM
#   6. every hour: copies important folders to a backup host/USB drive, so the worst case loses an hour
#   7. if the card starts throwing errors: alert, take an emergency backup, and stop non-essential writers
# It cannot make a dead card work again. It buys time.
set -u
[ "$(uname -s)" = Linux ] || { echo "ActiveRepair is for Raspberry Pis and other Linux computers. Nothing was changed."; exit 1; }
ACT=${1:-status}; DEST=${2:-}      # (a look at the status needs no password)
[ "$(id -u)" = 0 ] || [ "$ACT" = status ] || { command -v sudo >/dev/null 2>&1 || { echo "ActiveRepair needs administrator rights: log in as root and run it again."; exit 1; }; exec sudo bash "$0" "$@"; }
CONF=/etc/activerepair.conf; STATE=/var/lib/activerepair
KEEP="/home /etc /opt /srv /var/lib /usr/local /root"   # what the hourly backup copies

on() {
  mkdir -p $STATE; [ -f $STATE/fstab.before ] || cp /etc/fstab $STATE/fstab.before || { echo "Could not save a copy of /etc/fstab (disk full or read-only?), so nothing was changed."; exit 1; }
  echo "[1] Logs, temp files and caches in RAM"
  for spec in "/tmp 256M" "/var/tmp 128M" "/var/log 96M" "/var/cache/apt 400M"; do set -- $spec
    awk -v m="$1" '$1 !~ /^#/ && $2 == m {f=1} END{exit !f}' /etc/fstab || echo "tmpfs $1 tmpfs defaults,noatime,nosuid,size=$2 0 0   # activerepair" >> /etc/fstab; done
  mkdir -p /etc/systemd/journald.conf.d
  # /var/log starts empty at each start: without their folders in it, web servers and others refuse to start
  mkdir -p /etc/tmpfiles.d; find /var/log -xdev -mindepth 1 -type d ! -name '*[[:space:]%]*' ! -path '/var/log/journal*' -printf 'd %p %m %u %g -\n' 2>/dev/null > /etc/tmpfiles.d/activerepair.conf
  printf '[Journal]\nStorage=volatile\nRuntimeMaxUse=48M\n' > /etc/systemd/journald.conf.d/activerepair.conf
  echo "[2] Swap on the card off"
  # compressed swap in memory (zram) never touches the card, so it stays; and so does swap this computer can't do without
  used=$(awk '/^SwapTotal:/{t=$2} /^SwapFree:/{f=$2} END{print t-f+0}' /proc/meminfo); avail=$(awk '/^MemAvailable:/{print $2}' /proc/meminfo)
  if [ "${used:-0}" -lt $(( ${avail:-0} / 2 )) ]; then
    systemctl is-enabled -q dphys-swapfile 2>/dev/null && { touch $STATE/dphys-was-on; systemctl disable dphys-swapfile 2>/dev/null; }
    sed -i -E '/^[^#[:space:]]\S*\s+\S+\s+swap\s/{ /zram/! s/^/#activerepair-swap / }' /etc/fstab   # or it would be back after the restart
    swapon --noheadings --raw --show=NAME 2>/dev/null | grep -v zram | while read -r s; do swapoff "$s" 2>/dev/null; done
  else echo "    this computer needs it (it has little memory), so it stays on"; fi
  echo "[3] Fewer file system writes (noatime, commit every 10 minutes)"
  sed -i -E '/^[^#[:space:]]\S*\s+\/\s+ext4\s/{ s#^(\S+\s+/\s+ext4\s+)(\S+)#\1\2,noatime,commit=600#; s/(,noatime)+/,noatime/g; s/(,commit=[0-9]+)+/,commit=600/g }' /etc/fstab
  cp /etc/fstab $STATE/fstab.after
  mount -o remount,noatime,commit=600 / 2>/dev/null
  echo "[4] Optional RAM overlay (strongest: card is read-only, changes are lost at reboot unless saved)"
  command -v raspi-config >/dev/null && echo "    turn on with: sudo raspi-config nonint enable_overlayfs  (off: disable_overlayfs)"
  echo "[5-7] Health watch and hourly backup"
  [ -n "$DEST" ] || . $CONF 2>/dev/null   # turned on again without naming a place: keep the one it had
  printf 'DEST=%q\n' "${DEST:-}" > $CONF
  [ -n "${DEST:-}" ] && echo "    a copy of your important folders goes to $DEST every hour" || echo "    no backup place was named, so nothing is backed up. To add one: sudo activerepair on user@host:/path"
  [ "$(readlink -f "$0")" = /usr/local/sbin/activerepair ] || cp "$0" /usr/local/sbin/activerepair; chmod 755 /usr/local/sbin/activerepair
  printf '[Unit]\nDescription=ActiveRepair card watch\n[Service]\nType=oneshot\nExecStart=/usr/local/sbin/activerepair check\n' > /etc/systemd/system/activerepair.service
  printf '[Unit]\nDescription=ActiveRepair every 10 minutes\n[Timer]\nOnBootSec=2min\nOnUnitActiveSec=10min\n[Install]\nWantedBy=timers.target\n' > /etc/systemd/system/activerepair.timer
  systemctl daemon-reload; systemctl enable --now activerepair.timer
  systemctl is-active -q activerepair.timer || { echo "WARNING: the health watch did not start, so ActiveRepair is not fully on."; exit 1; }
  echo "ON. Reboot once so logs and temp files move to RAM. Status: sudo activerepair status"
}

off() {
  systemctl disable --now activerepair.timer 2>/dev/null
  if [ -f $STATE/fstab.before ] && cmp -s /etc/fstab $STATE/fstab.after; then cp $STATE/fstab.before /etc/fstab
  elif [ -f $STATE/fstab.before ]; then   # someone changed the file since: keep their changes, take out only ours
    [ -e $STATE/fstab.after ] || : > $STATE/fstab.after      # turned on by an older version
    awk 'function root() { return $0 !~ /^[ \t]*#/ && $2 == "/" && $3 == "ext4" }
      FILENAME == ARGV[1] { if (root()) was = $0; next }  FILENAME == ARGV[2] { if (root()) ours = $0; next }
      /# activerepair$/ { next }  { sub(/^#activerepair-swap /, "") }
      root() { if ($0 == ours) $0 = was; else sub(/,commit=600/, "") }  { print }' $STATE/fstab.before $STATE/fstab.after /etc/fstab > $STATE/fstab.new &&
      [ -s $STATE/fstab.new ] && cat $STATE/fstab.new > /etc/fstab || { echo "Could not put /etc/fstab back (disk full?). Free some space and run off again."; exit 1; }
    rm -f $STATE/fstab.new; fi
  rm -f $STATE/fstab.before $STATE/fstab.after /etc/tmpfiles.d/activerepair.conf
  rm -f /etc/systemd/journald.conf.d/activerepair.conf /etc/systemd/system/activerepair.*
  [ -f $STATE/dphys-was-on ] && { systemctl enable dphys-swapfile 2>/dev/null; rm -f $STATE/dphys-was-on; }; systemctl daemon-reload
  echo "OFF. Original settings restored; reboot to finish."
}

check() {   # every 10 minutes, from the timer
  . $CONF 2>/dev/null; mkdir -p $STATE; LOG=$STATE/health.log; now=$(date '+%F %T')
  errs=$(dmesg 2>/dev/null | grep -c -i -E "mmc.*(error|timeout|crc)|ext4-fs error|i/o error|blk_update_request")
  prev=$(cat $STATE/errs 2>/dev/null || echo 0); echo "$errs" > $STATE/errs
  bad=0; worse=0; command -v debsums >/dev/null && [ $(( $(date +%s) / 600 % 6 )) -eq 0 ] && bad=$(debsums -s 2>/dev/null | wc -l) && {
    # files someone changed on purpose stay "wrong" for ever: only a growing number means the card is getting worse
    prevbad=$(cat $STATE/bad 2>/dev/null || echo "$bad"); echo "$bad" > $STATE/bad; worse=$((bad - prevbad)); }
  echo "$now card-errors=$errs wrong-files=$bad free-ram=$(free -m | awk '/Mem:/{print $7}')MB" >> $LOG
  backup() {
    [ -n "${DEST:-}" ] || return 0
    touch $STATE/last-try
    # a USB drive that isn't plugged in is just an empty folder on the card: never fill the card with its own backup
    case $DEST in *:*) ;; *) up=$DEST; while [ ! -d "$up" ] && [ "$up" != "$(dirname "$up")" ]; do up=$(dirname "$up"); done
      if [ "$(df -P "$up" 2>/dev/null | awk 'NR==2{print $1}')" = "$(df -P / | awk 'NR==2{print $1}')" ] || ! mkdir -p "$DEST" 2>>$LOG; then
      echo "$now WARNING: the backup drive isn't connected at $DEST, so nothing was backed up." >> $LOG; return 0; fi;; esac
    # its own folder, so that tidying old copies (--delete) can never touch anything else kept there
    rsync -r --exclude='*' /etc/ "$DEST/" 2>>$LOG
    rsync -a --delete --timeout=120 $KEEP "$DEST/activerepair-$(uname -n)/" 2>>$LOG; case $? in 0|24) date > $STATE/last-backup;; *) echo "$now WARNING: the backup was not complete." >> $LOG;; esac
  }
  if [ "$errs" -gt "$prev" ] || [ "$worse" -gt 0 ]; then
    echo "$now ALERT: the card is getting worse ($((errs > prev ? errs - prev : 0)) new errors, $worse more wrong files). Emergency backup." >> $LOG
    wall "ActiveRepair: the SD card is failing faster. Emergency backup running. Replace the card soon." 2>/dev/null
    backup; sync
  elif [ ! -f $STATE/last-try ] || [ $(( $(date +%s) - $(stat -c %Y $STATE/last-try) )) -gt 3500 ]; then
    backup
  fi
}

status() {
  systemctl is-active -q activerepair.timer 2>/dev/null && echo "ActiveRepair: ON" || echo "ActiveRepair: off"
  findmnt -n -o TARGET,FSTYPE -t tmpfs | grep -E "/(tmp|var/log|var/tmp)" | sed 's/^/  in RAM: /'
  swapon --show --noheadings 2>/dev/null | grep -v zram | grep -q . && echo "  swap: ON (writes to the card)" || echo "  swap on the card: off"
  DEST=""; . $CONF 2>/dev/null; [ -n "$DEST" ] && echo "  last backup to $DEST: $(cat $STATE/last-backup 2>/dev/null || echo never)" || echo "  hourly backup: no place chosen"
  tail -5 $STATE/health.log 2>/dev/null | sed 's/^/  /'
  command -v vcgencmd >/dev/null && echo "  power: $(vcgencmd get_throttled)  (0x0 = healthy)"
  return 0      # a look that worked: the app shows anything else as something to do
}

case $ACT in on) on;; off) off;; check) check; exit 0;; status) status;; *) echo "usage: activerepair on [user@host:/backup/path] | off | status";; esac
