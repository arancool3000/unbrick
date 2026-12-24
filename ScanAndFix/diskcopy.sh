#!/bin/bash
# Unbrick: copy or restore a whole disk (from the rescue system). Our own replacement for Rescuezilla's main jobs.
#   bash diskcopy.sh            menu: copy a disk to another disk, save a disk as an image file, restore an image
# Safety: the target is never the rescue stick or the source; a target smaller than the source is refused;
# the person types the target disk's name to confirm; a copy is checked (checksum) afterwards.
set -u -o pipefail
STICK=${STICK:-$(cd "$(dirname "$0")/.." && pwd)}
LOG="$STICK/Reports/details/diskcopy.log"; mkdir -p "$(dirname "$LOG")" 2>/dev/null || LOG=/tmp/diskcopy.log
exec 3>&1 2>>"$LOG"      # 3 is always the screen, also in the middle of a pipe
say() { echo "  $*"; }
# the whole disk(s) under a folder: partition, whole-disk stick, encryption or LVM alike
under() { local s; s=$(findmnt -no SOURCE --target "$1" | head -1); s=${s%%[*}; [ -b "$s" ] && lsblk -srpno NAME,TYPE "$s" | awk '$2=="disk"{print $1}'; }
NEVER=" $( { under "$STICK"; under /; } | sort -u | tr '\n' ' ')"

disks() { lsblk -dpno NAME,SIZE,MODEL,TYPE | awk '$NF=="disk"' | grep -v -E '/dev/(loop|ram|zram)' | while IFS= read -r l; do case "$NEVER" in *" ${l%% *} "*) ;; *) echo "$l";; esac; done; }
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
  local name was; name=$(basename "$1"); was=$(ident "$1")
  say "EVERYTHING on $1 ($(lsblk -dno SIZE,MODEL "$1")) will be replaced. This is what's on it now:"
  lsblk -no NAME,SIZE,FSTYPE,LABEL "$1" | sed 's/^/      /'
  printf '  To go ahead, type its name (%s): ' "$name"; read -r t; [ "$t" = "$name" ] || { say "Not confirmed: nothing was changed."; return 1; }
  [ -n "$was" ] && [ "$was" = "$(ident "$1")" ] || { say "$1 is a different disk now (something was unplugged). Nothing was changed."; return 1; }
}
ident() { lsblk -bno SIZE,VENDOR,MODEL,SERIAL,LABEL,UUID "$1"; }   # names like sdb move to another disk after replugging
unmount_all() {  # fails if anything on the disk stays in use
  local p n; for n in 1 2 3 4 5; do for p in $(lsblk -rpno NAME "$1"); do umount "$p" 2>/dev/null; done; done
  [ -z "$(lsblk -rno MOUNTPOINT "$1" | tr -d ' \n')" ]
}
# wipefs only looks here (-n). It refuses a disk that's in use in ways mounts don't show: ZFS, Btrfs, RAID
let_go() { unmount_all "$1" && { ! command -v wipefs >/dev/null || wipefs -a -n -q "$1"; }; }
progress() {  # dd's messages in, $1 total bytes: one line on the screen that keeps changing; read and write errors go to the log
  local l; while IFS= read -r -d $'\r' l || [ -n "$l" ]; do
    [[ "$l" =~ \(([^,\)]+).*copied,.*,\ ([^,]+/s) ]] && printf '\r  %s of %s done, %s        ' "${BASH_REMATCH[1]}" "$(numfmt --to=si --suffix=B "$1")" "${BASH_REMATCH[2]}" >&3
    case "$l" in *rror*) printf '%s\n' "$l" >>"$LOG";; esac
  done; echo >&3
}
blocks() { echo $(( ($1 + 4194303) / 4194304 )); }        # stops dd at the end even if the disk drops out

copy_disk() {
  say "Copy a whole disk onto another disk."; pick "Copy FROM which disk" || return; local src=$PICKED
  pick "Copy ONTO which disk" || return; local dst=$PICKED
  [ "$src" = "$dst" ] && { say "That's the same disk."; return; }
  [ "$(bytes "$dst")" -ge "$(bytes "$src")" ] || { say "$dst is smaller than $src, so the copy wouldn't fit. Nothing was changed."; return; }
  local srcwas; srcwas=$(ident "$src"); confirm "$dst" || return
  [ "$srcwas" = "$(ident "$src")" ] || { say "$src is a different disk now (something was unplugged). Nothing was changed."; return; }
  let_go "$dst" || { say "$dst is still in use, or it's write-protected. Nothing was changed."; return; }
  unmount_all "$src" || say "WARNING: $src is in use, so the copy may not be perfectly consistent."
  say "Copying. This can take an hour or more for a big disk. Damaged spots are skipped and listed in the log."
  local size; size=$(bytes "$src")
  # dd's own verdict isn't used: padding the last block makes it complain on a same-size disk. The check below decides.
  dd if="$src" of="$dst" bs=4M count="$(blocks "$size")" conv=noerror,sync,fsync status=progress 2>&1 | progress "$size"
  say "Checking the copy. This takes about as long again..."; blockdev --flushbufs "$dst"
  if cmp -n "$size" "$src" "$dst" >/dev/null 2>&1; then say "$(date +%H:%M:%S) FIXED the copy matches the original."
    [ "$(bytes "$dst")" -gt $((size + 1000000000)) ] && say "The extra space on the bigger disk isn't used yet. You can enlarge the last partition later."
    say "Next: switch off and take one of the two disks out before you start the computer again, as they are now identical twins."
  else say "WARNING: the copy differs from the original, or it stopped early (damaged spots, or a disk dropped out). Keep the original. See the log."; fi
}
save_image() {
  say "Save a whole disk as an image file (on the stick, or on another disk)."; pick "Save which disk" || return; local src=$PICKED
  local dir="$STICK/Images"; mkdir -p "$dir"; local img="$dir/$(basename "$src")-$(date +%Y%m%d-%H%M).img.zst"
  local free; free=$(df -B1 --output=avail "$dir" | tail -1)
  say "Saving to $img (compressed). Free space there: $(numfmt --to=iec "$free")."
  unmount_all "$src" || say "WARNING: $src is in use, so the image may not be perfectly consistent."
  local size st; size=$(bytes "$src"); [ "${size:-0}" -gt 0 ] || { say "$src couldn't be read."; return; }
  dd if="$src" bs=4M count="$(blocks "$size")" conv=noerror,sync status=progress 2> >(progress "$size") | zstd -T0 -3 -q -o "$img.part"; st=("${PIPESTATUS[@]}")
  if [ "${st[1]}" = 0 ] && sync && mv "$img.part" "$img" && (cd "$dir" && sha256sum "$(basename "$img")" > "$(basename "$img").sha256") && echo "$size" > "$img.size"; then
    if [ "${st[0]}" = 0 ]; then say "$(date +%H:%M:%S) FIXED the image is saved and fingerprinted: $(basename "$img")"
    else say "WARNING: the image is saved ($(basename "$img")), but parts of the disk couldn't be read and are blank in it. See the log."; fi
  else say "WARNING: the image couldn't be finished (the stick may be full, or its format may not allow files over 4 GB). The part saved is kept as .part and can't be restored."; fi
}
restore_image() {
  local dir="$STICK/Images" i=0 f; local -a L
  for f in "$dir"/*.img.zst "$dir"/*.img; do [ -f "$f" ] && { i=$((i+1)); L[$i]=$f; say "$i) $(basename "$f")"; }; done
  [ $i = 0 ] && { say "No saved images in the stick's Images folder."; return; }
  printf '  Restore which image (number): '; read -r k; [[ "$k" =~ ^[0-9]+$ ]] && [ "$k" -ge 1 ] && [ "$k" -le $i ] || return
  local img=${L[$k]}
  [ -f "$img.sha256" ] && { say "Checking the image..."; [ "$(cut -d' ' -f1 "$img.sha256")" = "$(sha256sum < "$img" | cut -d' ' -f1)" ] || { say "The image is damaged; restoring it is not safe."; return; }; }
  local size room; read_img() { case "$img" in *.zst) zstd -dcq "$img";; *) cat "$img";; esac; }
  say "Measuring the image..."; size=$(read_img | wc -c) || { say "The image is damaged; restoring it is not safe. Nothing was changed."; return; }
  [ -f "$img.size" ] && size=$(cat "$img.size")      # the disk's real size; the image itself is rounded up to 4 MB
  pick "Restore ONTO which disk" || return; local dst=$PICKED; room=$(bytes "$dst")
  if [ ! -f "$img.size" ] && [ "$size" -gt "$room" ] && [ $((size - room)) -lt 4194304 ]; then size=$room; fi
  [ "$size" -gt 0 ] && [ "$room" -ge "$size" ] || { say "$dst is smaller than the disk in the image, so it wouldn't fit. Nothing was changed."; return; }
  confirm "$dst" || return; let_go "$dst" || { say "$dst is still in use, or it's write-protected. Nothing was changed."; return; }
  { read_img | head -c "$size"; [ "${PIPESTATUS[1]}" = 0 ]; } | dd of="$dst" bs=4M iflag=fullblock conv=fsync status=progress 2>&1 | progress "$size" \
    && say "Checking it..." && blockdev --flushbufs "$dst" && [ "$(read_img | head -c "$size" | sha256sum)" = "$(head -c "$size" "$dst" | sha256sum)" ] && say "$(date +%H:%M:%S) FIXED the disk was restored from $(basename "$img")." || say "WARNING: the restore didn't finish, or the disk doesn't hold what was written. See the log."
}

[ -n "$(under "$STICK")" ] || { echo "  Unbrick can't tell which disk is its own stick, so copying whole disks isn't safe just now. Nothing was changed."; exit 1; }
[ "$(id -u)" = 0 ] || { echo "  Disk copy must run as the rescue system's administrator."; exit 1; }
while true; do
  c=$(whiptail --title " Copy or Restore a Whole Disk " --menu "Nothing is changed until you type the target disk's name." 16 70 4 \
    1 "Copy a disk onto another disk" 2 "Save a disk as an image file" 3 "Restore a disk from an image" 4 "Back" 2>&1 >/dev/tty) || exit 0
  clear; echo
  case $c in 1) copy_disk;; 2) save_image;; 3) restore_image;; *) exit 0;; esac
  echo; printf '  Press any key to go back.'; read -r -s -n 1 _; echo
done
