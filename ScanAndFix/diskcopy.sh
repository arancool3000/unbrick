#!/bin/bash
# Unbrick: copy or restore a whole disk (from the rescue system). Our own replacement for Rescuezilla's main jobs.
#   bash diskcopy.sh            menu: copy a disk to another disk, save a disk as an image file, restore an image
# Safety: the target is never the rescue stick or the source; a target smaller than the source is refused;
# the person types the target disk's name to confirm; a copy is checked (checksum) afterwards.
set -u
STICK=${STICK:-$(cd "$(dirname "$0")/.." && pwd)}
LOG="$STICK/Reports/details/diskcopy.log"; mkdir -p "$(dirname "$LOG")" 2>/dev/null || LOG=/tmp/diskcopy.log
exec 2>>"$LOG"
say() { echo "  $*"; }
STICKDISK=$(lsblk -no PKNAME "$(findmnt -no SOURCE --target "$STICK" 2>/dev/null)" 2>/dev/null)

disks() { lsblk -dpno NAME,SIZE,MODEL,TYPE | awk '$NF=="disk"' | grep -v "/dev/$STICKDISK " | grep -v -E '/dev/(loop|ram|zram)'; }
pick() {  # $1 prompt -> PICKED
  local i=0 line; local -a L
  while IFS= read -r line; do i=$((i+1)); L[$i]=$line; say "$i) $line"; done < <(disks)
  [ $i = 0 ] && { say "No disks found (the Unbrick stick itself is never listed)."; return 1; }
  printf '  %s (number): ' "$1"; read -r k
  [[ "$k" =~ ^[0-9]+$ ]] && [ "$k" -ge 1 ] && [ "$k" -le $i ] || { say "Nothing chosen."; return 1; }
  PICKED=$(echo "${L[$k]}" | awk '{print $1}')
}
bytes() { blockdev --getsize64 "$1"; }
confirm() {  # $1 disk
  local name; name=$(basename "$1")
  say "EVERYTHING on $1 ($(lsblk -dno SIZE,MODEL "$1")) will be replaced."
  printf '  To go ahead, type its name (%s): ' "$name"; read -r t; [ "$t" = "$name" ] || { say "Not confirmed: nothing was changed."; return 1; }
}
unmount_all() { for p in $(lsblk -rpno NAME "$1" | tail -n +2); do umount "$p" 2>/dev/null; done; }

copy_disk() {
  say "Copy a whole disk onto another disk."; pick "Copy FROM which disk" || return; local src=$PICKED
  pick "Copy ONTO which disk" || return; local dst=$PICKED
  [ "$src" = "$dst" ] && { say "That's the same disk."; return; }
  [ "$(bytes "$dst")" -ge "$(bytes "$src")" ] || { say "$dst is smaller than $src, so the copy wouldn't fit. Nothing was changed."; return; }
  confirm "$dst" || return; unmount_all "$src"; unmount_all "$dst"
  say "Copying. This can take an hour or more for a big disk. Damaged spots are skipped and listed in the log."
  if dd if="$src" of="$dst" bs=4M conv=noerror,sync,fsync status=progress 2>&1 | tr '\r' '\n' | grep --line-buffered -E 'copied' | tail -1; then
    say "Checking the copy..."
    local n=$(( $(bytes "$src") / 4194304 ))
    if cmp -n $((n*4194304)) "$src" "$dst" >/dev/null 2>&1; then say "$(date +%H:%M:%S) FIXED the copy matches the original."
    else say "WARNING: the copy differs from the original in places (usually damaged spots on the original). See the log."; fi
  fi
}
save_image() {
  say "Save a whole disk as an image file (on the stick, or on another disk)."; pick "Save which disk" || return; local src=$PICKED
  local dir="$STICK/Images"; mkdir -p "$dir"; local img="$dir/$(basename "$src")-$(date +%Y%m%d-%H%M).img.zst"
  local free; free=$(df -B1 --output=avail "$dir" | tail -1)
  say "Saving to $img (compressed). Free space there: $(numfmt --to=iec "$free")."
  unmount_all "$src"
  if dd if="$src" bs=4M conv=noerror,sync status=progress 2>>"$LOG" | zstd -T0 -3 -q -o "$img"; then
    sha256sum "$img" > "$img.sha256"; say "$(date +%H:%M:%S) FIXED the image is saved and fingerprinted: $(basename "$img")"
  else say "WARNING: the image couldn't be finished (the stick may be full). The part saved is kept."; fi
}
restore_image() {
  local dir="$STICK/Images" i=0 f; local -a L
  for f in "$dir"/*.img.zst "$dir"/*.img; do [ -f "$f" ] && { i=$((i+1)); L[$i]=$f; say "$i) $(basename "$f")"; }; done
  [ $i = 0 ] && { say "No saved images in the stick's Images folder."; return; }
  printf '  Restore which image (number): '; read -r k; [[ "$k" =~ ^[0-9]+$ ]] && [ "$k" -ge 1 ] && [ "$k" -le $i ] || return
  local img=${L[$k]}
  [ -f "$img.sha256" ] && { say "Checking the image..."; (cd "$(dirname "$img")" && sha256sum -c --quiet "$(basename "$img").sha256") || { say "The image is damaged; restoring it is not safe."; return; }; }
  pick "Restore ONTO which disk" || return; local dst=$PICKED; confirm "$dst" || return; unmount_all "$dst"
  case "$img" in *.zst) zstd -dc "$img";; *) cat "$img";; esac | dd of="$dst" bs=4M conv=fsync status=progress 2>>"$LOG" \
    && say "$(date +%H:%M:%S) FIXED the disk was restored from $(basename "$img")." || say "WARNING: the restore didn't finish. See the log."
}

[ "$(id -u)" = 0 ] || { echo "  Disk copy must run as the rescue system's administrator."; exit 1; }
while true; do
  c=$(whiptail --title " Copy or Restore a Whole Disk " --menu "Nothing is changed until you type the target disk's name." 16 70 4 \
    1 "Copy a disk onto another disk" 2 "Save a disk as an image file" 3 "Restore a disk from an image" 4 "Back" 2>&1 >/dev/tty) || exit 0
  clear; echo
  case $c in 1) copy_disk;; 2) save_image;; 3) restore_image;; *) exit 0;; esac
  echo; read -r -s -n 1 -p "  Press any key to go back." _; echo
done
