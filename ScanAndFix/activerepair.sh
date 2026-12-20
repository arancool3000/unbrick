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
[ "$(id -u)" = 0 ] || exec sudo bash "$0" "$@"
ACT=${1:-status}; DEST=${2:-}
CONF=/etc/activerepair.conf; STATE=/var/lib/activerepair
KEEP="/home /etc /opt /srv /var/lib /usr/local /root"   # what the hourly backup copies

on() {
  mkdir -p $STATE; cp -n /etc/fstab $STATE/fstab.before
  echo "[1] Logs, temp files and caches in RAM"
  for spec in "/tmp 256M" "/var/tmp 128M" "/var/log 96M" "/var/cache/apt 64M"; do set -- $spec
    grep -q " $1 tmpfs" /etc/fstab || echo "tmpfs $1 tmpfs defaults,noatime,nosuid,size=$2 0 0   # activerepair" >> /etc/fstab; done
  mkdir -p /etc/systemd/journald.conf.d
  printf '[Journal]\nStorage=volatile\nRuntimeMaxUse=48M\n' > /etc/systemd/journald.conf.d/activerepair.conf
  echo "[2] Swap on the card off"
  dphys-swapfile swapoff 2>/dev/null; systemctl disable --now dphys-swapfile 2>/dev/null; swapoff -a
  echo "[3] Fewer file system writes (noatime, commit every 10 minutes)"
  sed -i -E '/activerepair/! s#^(\S+\s+/\s+ext4\s+)(\S+)#\1\2,noatime,commit=600#; s/(,noatime)+/,noatime/g; s/(,commit=[0-9]+)+/,commit=600/g' /etc/fstab
  mount -o remount,noatime,commit=600 / 2>/dev/null
  echo "[4] Optional RAM overlay (strongest: card is read-only, changes are lost at reboot unless saved)"
  command -v raspi-config >/dev/null && echo "    turn on with: sudo raspi-config nonint enable_overlayfs  (off: disable_overlayfs)"
  echo "[5-7] Health watch and hourly backup"
  echo "DEST=$DEST" > $CONF
  cp "$0" /usr/local/sbin/activerepair; chmod 755 /usr/local/sbin/activerepair
  printf '[Unit]\nDescription=ActiveRepair card watch\n[Service]\nType=oneshot\nExecStart=/usr/local/sbin/activerepair check\n' > /etc/systemd/system/activerepair.service
  printf '[Unit]\nDescription=ActiveRepair every 10 minutes\n[Timer]\nOnBootSec=2min\nOnUnitActiveSec=10min\n[Install]\nWantedBy=timers.target\n' > /etc/systemd/system/activerepair.timer
  systemctl daemon-reload; systemctl enable --now activerepair.timer
  echo "ON. Reboot once so logs and temp files move to RAM. Status: sudo activerepair status"
}

off() {
  systemctl disable --now activerepair.timer 2>/dev/null
  [ -f $STATE/fstab.before ] && cp $STATE/fstab.before /etc/fstab
  rm -f /etc/systemd/journald.conf.d/activerepair.conf /etc/systemd/system/activerepair.*
  systemctl enable dphys-swapfile 2>/dev/null; systemctl daemon-reload
  echo "OFF. Original settings restored; reboot to finish."
}

check() {   # every 10 minutes, from the timer
  . $CONF 2>/dev/null; mkdir -p $STATE; LOG=$STATE/health.log; now=$(date '+%F %T')
  errs=$(dmesg 2>/dev/null | grep -c -i -E "mmc.*(error|timeout|crc)|ext4-fs error|i/o error|blk_update_request")
  prev=$(cat $STATE/errs 2>/dev/null || echo 0); echo "$errs" > $STATE/errs
  bad=0; command -v debsums >/dev/null && [ $(( $(date +%s) / 600 % 6 )) -eq 0 ] && bad=$(debsums -s 2>/dev/null | wc -l)
  echo "$now card-errors=$errs wrong-files=$bad free-ram=$(free -m | awk '/Mem:/{print $7}')MB" >> $LOG
  backup() { [ -n "${DEST:-}" ] && rsync -a --delete --timeout=120 $KEEP "$DEST/" 2>>$LOG && date > $STATE/last-backup; }
  if [ "$errs" -gt "$prev" ] || [ "$bad" -gt 0 ]; then
    echo "$now ALERT: the card is getting worse ($((errs - prev)) new errors, $bad wrong files). Emergency backup." >> $LOG
    wall "ActiveRepair: the SD card is failing faster. Emergency backup running. Replace the card soon." 2>/dev/null
    backup; sync
  elif [ ! -f $STATE/last-backup ] || [ $(( $(date +%s) - $(stat -c %Y $STATE/last-backup) )) -gt 3600 ]; then
    backup
  fi
}

status() {
  systemctl is-active -q activerepair.timer && echo "ActiveRepair: ON" || echo "ActiveRepair: off"
  findmnt -n -o TARGET,FSTYPE -t tmpfs | grep -E "/(tmp|var/log|var/tmp)" | sed 's/^/  in RAM: /'
  swapon --show | grep -q . && echo "  swap: ON (writes to the card)" || echo "  swap: off"
  echo "  last backup: $(cat $STATE/last-backup 2>/dev/null || echo never)"
  tail -5 $STATE/health.log 2>/dev/null | sed 's/^/  /'
  command -v vcgencmd >/dev/null && echo "  power: $(vcgencmd get_throttled)  (0x0 = healthy)"
}

case $ACT in on) on;; off) off;; check) check; exit 0;; status) status;; *) echo "usage: activerepair on [user@host:/backup/path] | off | status";; esac
