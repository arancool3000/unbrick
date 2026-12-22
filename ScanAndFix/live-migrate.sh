#!/bin/bash
# Live Migrate: move a RUNNING Raspberry Pi (or other Linux server on an MBR disk) off a failing SD card
# onto a USB stick or SSD, then boot from it. No reinstall; services keep running while it copies.
#
#   sudo bash live-migrate.sh /dev/sdX          (sdX = the new USB drive. It is ERASED.)
#
# How: copies the card's partition layout to the new drive (the last partition grows to fill it), gives it a
# new disk ID, copies every partition live with rsync, runs a second quick pass with busy services paused,
# then points the new drive's fstab and cmdline.txt at itself. The old card is left untouched, as a fallback.
# For testing, SRC_DISK=/dev/loopN uses that disk instead of the one running the system.
set -euo pipefail
[ "$(id -u)" = 0 ] || exec sudo SRC_DISK="${SRC_DISK:-}" bash "$0" "$@"
DST=${1:-}; say() { printf '\n\033[1;36m%s\033[0m\n' "$*"; }
[ -b "$DST" ] || { echo "usage: sudo bash live-migrate.sh /dev/sdX   (the new USB drive)"; lsblk -d -o NAME,SIZE,MODEL,TRAN; exit 1; }
for t in rsync sfdisk mkfs.ext4 mkfs.vfat; do command -v $t >/dev/null || { echo "Needs $t (apt install rsync fdisk e2fsprogs dosfstools)"; exit 1; }; done

ROOTDEV=$(findmnt -n -o SOURCE /)
SRC=${SRC_DISK:-/dev/$(lsblk -n -o PKNAME "$ROOTDEV" | head -1)}
[ "$(readlink -f "$SRC")" = "$(readlink -f "$DST")" ] && { echo "That's the disk the system is running from. Pick the NEW drive."; exit 1; }
[ "$(lsblk -dno TYPE "$DST")" = part ] && { echo "$DST is one part of a drive. Give the whole drive, for example ${DST%%[0-9]*}."; exit 1; }
# a drive this computer is using is not a spare one
USEDBY=$(lsblk -nro MOUNTPOINT "$DST" | grep -v -E '^(/media/|/mnt/|/mnt$|/run/media/|$)' | head -3 | tr '\n' ' ' || true)
[ -n "$USEDBY" ] && { echo "$DST is in use by this computer ($USEDBY), so it can't be erased. Pick the NEW drive."; exit 1; }
part() { [[ $1 =~ [0-9]$ ]] && echo "${1}p$2" || echo "$1$2"; }

say "Source (failing): $SRC"; lsblk -o NAME,SIZE,FSTYPE,LABEL,MOUNTPOINT "$SRC"
say "Target (new, will be ERASED): $DST"; lsblk -o NAME,SIZE,MODEL "$DST"
SRCB=$(blockdev --getsize64 "$SRC"); DSTB=$(blockdev --getsize64 "$DST")
USED=$(lsblk -n -b -o SIZE "$SRC" | tail -n +2 | awk '{s+=$1} END{print s}')
DATA=$(lsblk -nro MOUNTPOINT "$SRC" | grep '^/' | while read -r m; do df -P -B1 "$m" | awk 'NR==2{print $3}'; done | awk '{s+=$1} END{printf "%.0f", s*1.1}' || true)
[ "$DSTB" -lt "${DATA:-0}" ] && { echo "The new drive is too small: this system holds about $(( DATA / 1000000000 + 1 )) GB. Nothing was changed."; exit 1; }
[ "$DSTB" -lt "$USED" ] && echo "Note: the new drive is smaller than the card's partitions; the last partition will be shrunk to fit."
read -r -p "Type MIGRATE to erase $DST and copy the running system onto it: " ok; [ "$ok" = MIGRATE ] || exit 1

say "1/6 Copying the partition layout"
umount "$DST"* 2>/dev/null || true
LAYOUT=$(sfdisk -d "$SRC" | grep -v -E '^(label-id|device|last-lba|sector-size)')
LABEL=$(sfdisk -d "$SRC" | awk '/^label:/{print $2}')
[ "$LABEL" = dos ] || { echo "Only MBR (dos) disks are supported (Raspberry Pi OS uses MBR)."; exit 1; }
NEWID=$(printf '0x%08x' $(( (RANDOM << 16) ^ RANDOM ^ ($(date +%s) & 0xffff) )))
# drop the size of the last partition so it grows to fill the new drive
echo "$LAYOUT" | sed -E '$ s/, *size= *[0-9]+//' | { echo "label-id: $NEWID"; cat; } | sfdisk -q --wipe always "$DST"
partprobe "$DST" 2>/dev/null || true; sleep 2
OLDPU=$(sfdisk --disk-id "$SRC" | sed 's/^0x//'); NEWPU=${NEWID#0x}

say "2/6 Formatting and copying each partition (system keeps running)"
N=$(lsblk -n -o NAME "$SRC" | tail -n +2 | wc -l); MNT=$(mktemp -d); declare -A FROM
for i in $(seq 1 "$N"); do
  s=$(part "$SRC" "$i"); d=$(part "$DST" "$i")
  fs=$(lsblk -n -o FSTYPE "$s"); lab=$(lsblk -n -o LABEL "$s"); mp=$(findmnt -n -o TARGET -S "$s" | head -1 || true)
  case $fs in
    vfat) mkfs.vfat -F 32 ${lab:+-n "$lab"} "$d" >/dev/null;;
    ext4|ext3|ext2) mkfs.$fs -q -F ${lab:+-L "$lab"} "$d";;
    swap) mkswap ${lab:+-L "$lab"} "$d" >/dev/null; continue;;
    *) echo "  partition $i ($fs): not a supported file system, copied raw"; dd if="$s" of="$d" bs=4M status=none; continue;;
  esac
  if [ -z "$mp" ]; then mp=$(mktemp -d); mount -o ro "$s" "$mp"; fi
  FROM[$i]=$mp; mkdir -p "$MNT/$i"; mount "$d" "$MNT/$i"
  echo "  partition $i ($fs${lab:+, $lab}) from $mp"
  rsync -aHAXx --numeric-ids --info=progress2 --exclude '/lost+found' "$mp/" "$MNT/$i/" || [ $? -eq 24 ]
done

say "3/6 Final pass with busy services paused (a few seconds of downtime)"
BUSY=$(systemctl list-units --type=service --state=running --no-legend --plain 2>/dev/null | awk '{print $1}' \
  | grep -v -E '^(ssh|sshd|systemd-|dbus|getty|serial-getty|user@|NetworkManager|wpa_supplicant|networking|cron|rsyslog|polkit|udisks|avahi|bluetooth|cloudflared|dhcpcd|dhclient|connman|iwd|hostapd|tailscaled|zerotier|openvpn|wg-quick|netbird|gdm|lightdm|sddm|display-manager|vnc|wayvnc|xrdp|rpi-connect)' || true)   # not what the person is connected through
[ -n "${SRC_DISK:-}" ] && BUSY=""   # test mode: leave the host alone
# whatever happens from here (an error, a closed window), the services come back on
trap '' HUP PIPE; trap 'for u in $BUSY; do systemctl start "$u" 2>/dev/null || true; done' EXIT; trap 'exit 130' INT TERM
for u in $BUSY; do systemctl stop "$u" 2>/dev/null || true; done; sync
for i in "${!FROM[@]}"; do rsync -aHAXx --numeric-ids --delete --exclude '/lost+found' "${FROM[$i]}/" "$MNT/$i/" || [ $? -eq 24 ]; done
for u in $BUSY; do systemctl start "$u" 2>/dev/null || true; done; trap - EXIT
DOWN=""; for u in $BUSY; do systemctl is-active -q "$u" 2>/dev/null || DOWN="$DOWN $u"; done
echo "  services back up: $(( $(echo $BUSY | wc -w) - $(echo $DOWN | wc -w) ))"
[ -n "$DOWN" ] && echo "  WARNING these did not start again:$DOWN"

say "4/6 Pointing the new drive at itself"
for i in "${!FROM[@]}"; do
  for f in "$MNT/$i/etc/fstab" "$MNT/$i/cmdline.txt"; do
    [ -f "$f" ] || continue; sed -i "s/PARTUUID=$OLDPU-/PARTUUID=$NEWPU-/g" "$f"; echo "  updated ${f#$MNT/$i/}"
  done
done
# the copy only starts by itself if its own settings now name the new drive
OLDREF=""; for f in "$MNT"/*/etc/fstab "$MNT"/*/cmdline.txt; do [ -f "$f" ] && grep -v '^[[:space:]]*#' "$f" | grep -q -E "(^|root=)(UUID=|/dev/(mmcblk|sd|nvme))" && OLDREF=1; done
grep -h "PARTUUID" "$MNT"/*/etc/fstab "$MNT"/*/cmdline.txt 2>/dev/null | sed 's/^/    /'

say "5/6 Checking the copy"
for i in "${!FROM[@]}"; do
  a=$(find "${FROM[$i]}" -xdev -type f 2>/dev/null | wc -l); b=$(find "$MNT/$i" -xdev -type f 2>/dev/null | wc -l)
  echo "  partition $i: $a files on the card, $b on the new drive"
done
for i in "${!FROM[@]}"; do umount "$MNT/$i"; done
for i in $(seq 1 "$N"); do d=$(part "$DST" "$i"); [[ $(lsblk -n -o FSTYPE "$d") == ext* ]] && { e2fsck -f -n "$d" >/dev/null 2>&1 && echo "  $d: file system clean" || echo "  WARNING $d: the file system on the new drive has errors. Don't rely on this copy: try another drive."; }; done

say "6/6 Booting from the new drive"
if command -v rpi-eeprom-config >/dev/null; then
  echo "  Pi 4/5: safest is to shut down, REMOVE the SD card, and power on. With no card, the Pi boots from USB."
  read -r -p "  Or make the Pi always try USB first, even with the card in? [y/N] " a
  if [[ $a =~ ^[yY] ]]; then
    rpi-eeprom-config > /tmp/boot.conf; sed -i '/^BOOT_ORDER=/d' /tmp/boot.conf; echo "BOOT_ORDER=0xf14" >> /tmp/boot.conf
    rpi-eeprom-config --apply /tmp/boot.conf && echo "  boot order: USB, then SD card (takes effect after reboot)"
  fi
else echo "  Shut down, remove the old card, and boot from the new drive (choose it in the boot menu if needed)."; fi
[ -n "$OLDREF" ] && echo "WARNING this system names its disks in a way that still points at the old card, so the new drive won't start by itself yet. Keep the old card."
say "Done. The old card is untouched: if anything is wrong, put it back and you're where you started."
