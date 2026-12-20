#!/bin/bash
# Build an Unbrick stick on a Mac. No Linux computer or virtual machine needed.
#
#   ./build-mac.sh list                    the drives you could use (internal drives are never listed)
#   ./build-mac.sh [16|32|64]              download and check everything for that size
#   ./build-mac.sh [16|32|64] disk4        ...then ERASE disk4 and build the stick on it
#   WIN_ISO=~/Win11.iso ./build-mac.sh 32 disk4     also add a Windows install image you downloaded
#
# How it works, and why this way:
#   Ventoy (the boot menu) has no Mac installer. Its Linux installer, though, does only a handful of fixed
#   writes: an MBR partition table (partition 1 from sector 2048 to just before the last 32 MB, partition 2
#   "VTOYEFI" = the last 32 MB), its boot code (boot.img into the first 446 bytes, core.img into sectors
#   1-2047), its EFI partition image (ventoy.disk.img) into partition 2, a random disk ID, and an exFAT
#   format of partition 1. This script makes exactly those writes, from the files in Ventoy's own official
#   package (checked against Ventoy's published SHA-256), with the same sector arithmetic as Ventoy's
#   tool/ventoy_lib.sh, then reads every byte back to check the stick kept it. Partition 1 is formatted
#   with the Mac's own exFAT formatter, which Ventoy supports (it boots from exFAT, NTFS or FAT32).
#   Driving the Lima VM route instead would need Lima, a VM image download and USB pass-through, which the
#   Mac's virtualisation framework doesn't offer for USB sticks; this way needs nothing but macOS.
#   (MBR style, like build.sh. GPT and 4K-sector drives are not supported here; build.sh does both.)
#
# Safety: internal drives, the drive this Mac runs from, the drive holding this folder, and virtual disks
# are refused. You must type the disk name and its size before anything is erased. Downloads are checked
# against build-downloads.txt; a file that fails is moved to downloads/rejected/, never deleted.
# Run it as yourself (not with sudo); it asks for your Mac password only for the steps that write the stick.

HERE=$(cd "$(dirname "$0")" && pwd) || exit 1
cd "$HERE" || exit 1
DL="${UNBRICK_DOWNLOADS:-$HERE/downloads}"   # UNBRICK_DOWNLOADS=/Volumes/Big/downloads to keep them elsewhere
LIST="$HERE/build-downloads.txt"
VENTOY=1.1.19
SYSRESC_ISO=systemrescue-13.04-amd64.iso
LABEL=Unbrick
mkdir -p "$DL" 2>/dev/null || { echo "Can't create the downloads folder in $HERE. Is this folder read-only?"; exit 1; }
LOG="$DL/build-mac.log"
WORK=""
STAGE=prepare
DISK=""
SUDO=""
export COPYFILE_DISABLE=1   # no "._" helper files on the stick

say()  { printf '%s\n' "$*"; }
log()  { printf '%s  %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "$LOG" 2>/dev/null; }
cleanup() {
  [ -n "$WORK" ] && [ -d "$WORK" ] && rm -rf "$WORK" 2>/dev/null   # our own scratch files only
  return 0
}
die() {
  say ""
  say "Stopped: $*"
  case $STAGE in
    disk)  say "The stick is not finished and won't boot yet. Run the same command again to start it over." ;;
    copy)  say "The stick boots but is missing files. Run the same command again to rebuild it." ;;
    *)     say "Nothing on any drive was changed." ;;
  esac
  say "(Technical details for a helper are in $LOG)"
  log "STOPPED at $STAGE: $*"
  [ -n "$DISK" ] && [ "$STAGE" != prepare ] && diskutil unmountDisk "/dev/$DISK" >/dev/null 2>&1
  cleanup
  exit 1
}
trap 'say ""; say "Cancelled."; STAGE=${STAGE}; die "you pressed Ctrl-C"' INT TERM
run() { log "run: $*"; "$@" >> "$LOG" 2>&1; }

[ "$(uname -s)" = Darwin ] || { say "This is the Mac builder. On Linux or a Raspberry Pi use build.sh; on Windows use build.ps1."; exit 1; }
log "==== build-mac.sh $* (macOS $(sw_vers -productVersion 2>/dev/null))"

usage() {
  say "Usage:"
  say "  ./build-mac.sh list                 show the drives you could use"
  say "  ./build-mac.sh 16                   download and check everything for a 16 GB stick (or 32, 64)"
  say "  ./build-mac.sh 16 disk4             ...then ERASE disk4 and build the stick on it"
  exit 1
}

# ---------- drive facts (from "diskutil info", which reads the same on every macOS version) ----------
dinfo() { diskutil info "$1" 2>/dev/null; }
field() { printf '%s\n' "$1" | sed -n "s|^ *$2: *||p" | head -1; }
disk_bytes() { printf '%s\n' "$1" | sed -n 's/^ *Disk Size:.*(\([0-9][0-9]*\) Bytes).*/\1/p' | head -1; }
whole_of() {   # the whole-disk name for a disk, partition or APFS volume (and the physical disk under APFS)
  local i p s
  i=$(dinfo "$1"); p=$(field "$i" "Part of Whole")
  printf '%s\n' "$p"
  s=$(field "$i" "APFS Physical Store")
  if [ -n "$s" ]; then field "$(dinfo "$s")" "Part of Whole"; fi
  # an APFS container's own physical stores
  p=$(field "$(dinfo "$p")" "APFS Physical Store"); [ -n "$p" ] && field "$(dinfo "$p")" "Part of Whole"
  return 0
}
gb() { echo $(( ($1 + 500000000) / 1000000000 )); }   # size in GB the way stick makers count it

protected_disks() {   # the Mac's own disks, and every disk holding something this build reads: never offered, never erased
  {
    local r p dev
    r=$(whole_of / | sed '/^$/d')
    if [ -n "$r" ]; then printf '%s\n' "$r"; else echo "?root"; fi   # unknown: why_not then refuses every disk
    [ -d /System/Volumes/Data ] && whole_of /System/Volumes/Data
    # this folder, the downloads, the Windows image to copy and the scratch folder: erasing their disk mid-build
    # would destroy them (the Windows image is the person's own file)
    for p in "$HERE" "$DL" "${WIN_ISO:-}" "${TMPDIR:-/tmp}"; do
      [ -n "$p" ] && [ -e "$p" ] || continue
      dev=$(df "$p" 2>/dev/null | awk 'NR==2{print $1}'); [ -n "$dev" ] && whole_of "$dev"
    done
  } | sed '/^$/d' | sort -u
}

ALLOW_IMAGE=no
BOOT_ONLY=no
PROTECTED=""
why_not() {   # prints a plain reason when a disk must not be used, nothing when it's fine
  local d=$1 i
  i=$(dinfo "$d")
  [ -n "$i" ] && [ "$(field "$i" "Device Identifier")" = "$d" ] || { echo "there is no drive called $d (run: ./build-mac.sh list)"; return; }
  [ "$(field "$i" "Whole")" = Yes ] || { echo "$d is a part of a drive, not a whole drive (use $(field "$i" "Part of Whole"))"; return; }
  [ -n "$PROTECTED" ] || PROTECTED=$(protected_disks)
  if printf '%s\n' "$PROTECTED" | grep -qxF '?root'; then echo "this Mac's own drive couldn't be identified, so no drive will be erased"; return; fi
  if printf '%s\n' "$PROTECTED" | grep -qxF "$d"; then echo "$d is a drive this Mac runs from, or holds this folder, the downloads, the Windows image or the scratch folder"; return; fi
  if [ "$(field "$i" "Device Location")" = Internal ] || [ "$(field "$i" "Internal")" = Yes ]; then
    echo "$d is an internal drive. Unbrick only builds onto plug-in sticks"; return; fi
  if [ "$(field "$i" "Virtual")" = Yes ]; then
    if [ "$(field "$i" "Protocol")" = "Disk Image" ] && [ "$ALLOW_IMAGE" = yes ]; then :; else
      echo "$d is a virtual disk, not a stick"; return; fi
  fi
  [ "$(field "$i" "Media Read-Only")" = Yes ] && { echo "$d is read-only (check the lock switch on an SD card)"; return; }
  local bs; bs=$(field "$i" "Device Block Size" | awk '{print $1}')
  [ "$bs" = 512 ] || { echo "$d uses ${bs:-unknown}-byte sectors; this builder only does the usual 512 (build.sh on Linux can do others)"; return; }
  local b; b=$(disk_bytes "$i")
  [ -n "$b" ] || { echo "the size of $d can't be read"; return; }
  [ "$b" -ge 4000000000 ] || { echo "$d is too small ($(gb "$b") GB)"; return; }
  [ "$b" -le 2199023255552 ] || { echo "$d is bigger than 2 TB, which the MBR boot layout can't use"; return; }
}

list_disks() {
  local any=no d i
  say "Drives you could build on (internal drives and this Mac's own disks are never shown):"
  for d in $(diskutil list 2>/dev/null | sed -n 's#^/dev/\(disk[0-9][0-9]*\).*#\1#p'); do
    [ -n "$(why_not "$d")" ] && continue
    i=$(dinfo "$d"); any=yes
    say "  $d   $(gb "$(disk_bytes "$i")") GB   $(field "$i" "Device / Media Name")   ($(field "$i" "Protocol"))"
  done
  [ $any = yes ] || say "  none found. Plug the stick in, wait a few seconds, and try again."
}

# ---------- downloads, each checked against build-downloads.txt ----------
sha256() { shasum -a 256 "$1" 2>/dev/null | awk '{print $1}'; }
human() { awk -v b="$1" 'BEGIN{ if (b>=1e9) printf "%.1f GB", b/1e9; else printf "%d MB", b/1e6+0.5 }'; }
fsize() { stat -f %z "$1" 2>/dev/null || echo 0; }

fetch() {   # url file  -> downloads to file.part with a plain progress line, resumes, renames when complete
  local url=$1 f=$2 pid n last=""
  log "download $url"
  curl -fsSL --retry 3 --retry-delay 5 --connect-timeout 30 -C - -o "$f.part" "$url" >> "$LOG" 2>&1 &
  pid=$!
  while kill -0 $pid 2>/dev/null; do
    n=$(human "$(fsize "$f.part")")
    [ "$n" != "$last" ] && printf '\r    %s so far   ' "$n" && last=$n
    sleep 2
  done
  wait $pid; local rc=$?
  printf '\r                              \r'
  [ $rc = 0 ] && mv -f "$f.part" "$f" && return 0
  # curl 33 = server can't resume; start that file over once
  if [ $rc = 33 ]; then mv -f "$f.part" "$f.part.old" 2>/dev/null
    curl -fsSL --retry 3 --connect-timeout 30 -o "$f.part" "$url" >> "$LOG" 2>&1 && mv -f "$f.part" "$f" && return 0; fi
  return 1
}

set_aside() {   # nothing is deleted: a bad file goes to downloads/rejected/
  mkdir -p "$DL/rejected"; mv -f "$1" "$DL/rejected/$(basename "$1").$(date +%Y%m%d-%H%M%S)" 2>/dev/null
}

VERIFIED="$DL/.verified"
already_ok() {   # skip re-hashing a big file we already checked (same name, size and time)
  [ -f "$VERIFIED" ] && grep -qxF "$2 $(fsize "$1") $(stat -f %m "$1") $3" "$VERIFIED"
}

download_all() {
  [ -f "$LIST" ] || die "build-downloads.txt is missing from $HERE."
  local tier check want name url f got total=0 n=0 notes=""
  while read -r tier check want name url; do
    case $tier in ''|\#*) continue;; esac
    [ "$SIZE" -ge "$tier" ] || continue
    n=$((n+1)); f="$DL/$name"
    if [ ! -s "$f" ]; then
      say "  Downloading $name"
      if ! fetch "$url" "$f"; then
        [ "$check" = optional ] && { say "    (not available right now; the stick works without it)"; continue; }
        die "$name couldn't be downloaded. Check the internet connection and run this again (it picks up where it stopped)."
      fi
    fi
    if already_ok "$f" "$name" "$want"; then total=$((total + $(fsize "$f"))); continue; fi
    say "  Checking $name"
    got=$(sha256 "$f")
    if [ "$got" != "$want" ]; then
      if [ "$check" = latest ] && [ "${STRICT:-0}" != 1 ]; then
        notes="$notes  $name is newer than the copy this list was checked with (new fingerprint $got)\n"
        log "latest-changed $name $got"
      else
        say "    $name doesn't match its known fingerprint. Setting it aside and downloading it again."
        set_aside "$f"
        fetch "$url" "$f" || die "$name couldn't be downloaded again."
        got=$(sha256 "$f")
        if [ "$got" != "$want" ]; then
          set_aside "$f"
          die "$name still doesn't match its known fingerprint, so it may have been tampered with or replaced. It was moved to downloads/rejected/ (not deleted)."
        fi
      fi
    fi
    echo "$name $(fsize "$f") $(stat -f %m "$f") $want" >> "$VERIFIED"
    total=$((total + $(fsize "$f")))
  done < "$LIST"
  [ -n "$notes" ] && { say "Note:"; printf "$notes"; }
  DL_TOTAL=$total
  say "All $n downloads for the $SIZE GB stick are here and checked ($(human "$total"))."
}

update_virus_definitions() {   # like build.sh: only when a freshclam is at hand; never fatal
  local fc=""
  if command -v freshclam >/dev/null 2>&1; then fc=freshclam
  elif [ -x "$HERE/Tools/Mac/clamav/bin/freshclam" ]; then fc="$HERE/Tools/Mac/clamav/bin/freshclam"; fi
  [ -n "$fc" ] || return 0
  say "  Updating virus definitions"
  mkdir -p "$HERE/Tools/clamav-db"
  printf 'DatabaseDirectory %s\nDatabaseMirror database.clamav.net\n' "$HERE/Tools/clamav-db" > "$DL/freshclam.conf"
  run "$fc" --config-file="$DL/freshclam.conf" || say "    virus definitions: update failed, try again later (the stick still works)"
}

# ---------- Ventoy, written the way Ventoy2Disk.sh writes it ----------
unxz_to() {   # in out
  if [ -x /usr/bin/compression_tool ] && /usr/bin/compression_tool -decode -a lzma -i "$1" -o "$2" >> "$LOG" 2>&1; then return 0; fi
  if command -v xz >/dev/null 2>&1 && xz -dc "$1" > "$2" 2>> "$LOG"; then return 0; fi
  if command -v python3 >/dev/null 2>&1 && python3 -I -c 'import lzma,shutil,sys; shutil.copyfileobj(lzma.open(sys.argv[1]), open(sys.argv[2],"wb"))' "$1" "$2" >> "$LOG" 2>&1; then return 0; fi
  return 1
}
le32() { printf '\\x%02x\\x%02x\\x%02x\\x%02x' $(($1 & 255)) $((($1 >> 8) & 255)) $((($1 >> 16) & 255)) $((($1 >> 24) & 255)); }
chs() {   # LBA -> 3 CHS bytes (255 heads, 63 sectors); past cylinder 1023 the standard "use LBA" marker
  local c=$(($1 / (255 * 63))) h=$((($1 / 63) % 255)) s=$(($1 % 63 + 1))
  if [ $c -gt 1023 ]; then printf '\\xfe\\xff\\xff'; else
    printf '\\x%02x\\x%02x\\x%02x' $h $((s | ((c >> 2) & 0xC0))) $((c & 255)); fi
}
mbr_entry() {   # active type start count
  printf '\\x%02x%s\\x%02x%s%s%s' "$1" "$(chs "$3")" "$2" "$(chs $(($3 + $4 - 1)))" "$(le32 "$3")" "$(le32 "$4")"
}

prepare_ventoy() {   # unpack Ventoy's own files and build the first 1 MiB of the stick in a scratch file
  local vt="$WORK/ventoy-$VENTOY"
  run tar -xzf "$DL/ventoy-$VENTOY-linux.tar.gz" -C "$WORK" \
      "ventoy-$VENTOY/boot/boot.img" "ventoy-$VENTOY/boot/core.img.xz" "ventoy-$VENTOY/ventoy/ventoy.disk.img.xz" "ventoy-$VENTOY/ventoy/version" \
    || die "Ventoy's package couldn't be unpacked."
  unxz_to "$vt/boot/core.img.xz" "$WORK/core.img" && unxz_to "$vt/ventoy/ventoy.disk.img.xz" "$WORK/ventoy.disk.img" \
    || die "Ventoy's boot files couldn't be unpacked (this Mac has no xz decompressor; macOS 12 or later has one built in)."
  [ "$(fsize "$vt/boot/boot.img")" = 512 ] && [ "$(fsize "$WORK/core.img")" = 1048064 ] && [ "$(fsize "$WORK/ventoy.disk.img")" = 33554432 ] \
    || die "Ventoy's boot files are not the expected size, so they were not used."
  [ "$(cat "$vt/ventoy/version" 2>/dev/null)" = "$VENTOY" ] || die "Ventoy's package is not version $VENTOY."
}

layout() {   # sectors -> P1_START P1_END P2_START, exactly as format_ventoy_disk_mbr in Ventoy's ventoy_lib.sh
  SECTORS=$1
  VENTOY_SECTOR_NUM=65536
  P1_START=2048
  P1_END=$((SECTORS - VENTOY_SECTOR_NUM - 1))
  P2_START=$((P1_END + 1))
  local mod=$((P2_START % 8))
  if [ $mod -gt 0 ]; then P1_END=$((P1_END - mod)); P2_START=$((P1_END + 1)); fi
}

make_head() {   # the first 2048 sectors: boot.img, disk ID, partition table, core.img
  local h="$WORK/head.img" vt="$WORK/ventoy-$VENTOY"
  run dd if=/dev/zero of="$h" bs=1048576 count=1 || return 1
  run dd if="$vt/boot/boot.img" of="$h" bs=446 count=1 conv=notrunc || return 1
  run dd if=/dev/urandom of="$h" bs=1 seek=384 count=16 conv=notrunc || return 1   # Ventoy's disk UUID
  run dd if=/dev/urandom of="$h" bs=1 seek=440 count=4 conv=notrunc || return 1    # disk signature
  printf "$(mbr_entry 128 7 $P1_START $((P1_END - P1_START + 1)))$(mbr_entry 0 239 $P2_START $VENTOY_SECTOR_NUM)" > "$WORK/pt.bin"
  printf '\x55\xaa' > "$WORK/sig.bin"
  [ "$(fsize "$WORK/pt.bin")" = 32 ] || return 1
  run dd if="$WORK/pt.bin" of="$h" bs=1 seek=446 conv=notrunc || return 1
  run dd if="$WORK/sig.bin" of="$h" bs=1 seek=510 conv=notrunc || return 1
  run dd if="$WORK/core.img" of="$h" bs=512 seek=1 conv=notrunc || return 1
  [ "$(fsize "$h")" = 1048576 ]
}

guard_disk() {   # right before every write: still the very drive that was confirmed, and still one we may erase.
  local r i      # (a stick pulled mid-build frees its number; the next disk to appear can take it)
  r=$(why_not "$DISK")
  [ -z "$r" ] || die "$DISK is not the stick you confirmed any more ($r). Nothing more was written to it."
  i=$(dinfo "$DISK")
  [ "$(disk_bytes "$i")" = "$BYTES" ] && [ "$(field "$i" "Device / Media Name")" = "$NAME" ] \
    || die "$DISK changed since you confirmed it (was the stick unplugged?). Nothing more was written to it."
}

rawwrite() {   # source dd-options...  -> writes to the whole stick; macOS may briefly hold it while it
  local src=$1 i=0; shift    # re-reads the partitions, so unmount and retry a few times
  while [ $i -lt 6 ]; do
    guard_disk
    run $SUDO dd if="$src" of="/dev/r$DISK" "$@" && return 0
    i=$((i+1)); sleep 2; run diskutil unmountDisk force "/dev/$DISK"
  done
  return 1
}
part1_matches() {   # partition 1 starts at sector 2048 and has Ventoy's size
  local i; i=$(dinfo "${DISK}s1"); [ -n "$i" ] || return 1
  [ "$(printf '%s\n' "$i" | sed -n 's/^ *Partition Offset: *\([0-9][0-9]*\) Bytes.*/\1/p')" = $((P1_START * 512)) ] &&
  [ "$(disk_bytes "$i")" = $(( (P1_END - P1_START + 1) * 512 )) ]
}

readback_same() {   # file sector-offset   -> compares the stick's bytes with the file
  local n=$(( $(fsize "$1") / 4096 ))
  guard_disk
  $SUDO dd if="/dev/r$DISK" bs=4096 skip=$(($2 / 8)) count=$n 2>> "$LOG" | cmp -s - "$1"
}

write_ventoy() {
  local raw="/dev/r$DISK" cluster=32768
  [ "$(gb "$BYTES")" -gt 32 ] && cluster=131072          # Ventoy: 32 KB clusters up to 32 GB, 128 KB above
  say "  Writing the boot menu (Ventoy $VENTOY)"
  run diskutil unmountDisk force "/dev/$DISK" || die "The stick is in use. Close any windows showing it and try again."
  make_head || die "The boot code couldn't be prepared."
  # clear the start of partition 2 (as Ventoy does) and the very end of the drive (an old GPT backup lives there)
  rawwrite /dev/zero bs=512 count=32 seek=$P2_START || die "Writing to the stick failed. It may be locked, failing, or unplugged."
  rawwrite /dev/zero bs=512 count=2048 seek=$((SECTORS - 2048)) || die "Writing to the stick failed."
  rawwrite "$WORK/head.img" bs=1048576 count=1 || die "Writing to the stick failed."
  # wait until the Mac shows partition 1 exactly where Ventoy's layout puts it (not an old partition still listed)
  local i=0
  until part1_matches; do
    i=$((i+1)); [ $i -gt 25 ] && die "The Mac didn't see the new partitions. Unplug the stick, plug it back in and run this again."
    sleep 1
  done
  run diskutil unmountDisk force "/dev/$DISK"
  say "  Formatting the stick (exFAT, named $LABEL)"
  guard_disk
  run $SUDO newfs_exfat -v "$LABEL" -b $cluster "/dev/r${DISK}s1" || die "Formatting the stick failed."
  run diskutil unmountDisk force "/dev/$DISK"
  rawwrite "$WORK/ventoy.disk.img" bs=4096 seek=$((P2_START / 8)) \
    || die "Writing the boot menu's own partition failed."
  sleep 2; run diskutil unmountDisk force "/dev/$DISK"   # the Mac may have opened the new VTOYEFI partition
  say "  Checking the stick kept every byte of the boot menu"
  readback_same "$WORK/head.img" 0 || die "The stick didn't keep the boot code. It may be failing or a fake-capacity stick."
  readback_same "$WORK/ventoy.disk.img" $P2_START || die "The stick didn't keep the boot menu's partition. It may be failing or a fake-capacity stick."
  log "ventoy layout ok: sectors=$SECTORS p1=$P1_START-$P1_END p2=$P2_START"
}

# ---------- the payload, as build.sh lays it out ----------
copy_one() { cp -X "$1" "$2" 2>> "$LOG" || die "Copying $(basename "$1") failed$( [ "$(df -k "$M" | awk 'NR==2{print $4}')" -lt 1024 ] && echo ': the stick is full')."; }
unzip_to() { mkdir -p "$2"; run unzip -q -o "$1" -d "$2"; local rc=$?; [ $rc -le 1 ] || [ "$3" = soft ] || die "Unpacking $(basename "$1") failed."; return 0; }

repo_files() {   # the repository's own files: tracked files only, so nothing personal (Reports, keys) rides along
  if [ -e "$HERE/.git" ] && command -v git >/dev/null 2>&1 && [ "$(git -C "$HERE" rev-parse --is-inside-work-tree 2>/dev/null)" = true ]; then
    git -C "$HERE" ls-files
  else
    (cd "$HERE" && find . -type f ! -path './downloads/*' ! -path './.git/*' ! -path './.claude/*' \
       ! -path './Reports/*' ! -path './Quarantine/*' ! -path './Learned/*' ! -path './Recovered/*' \
       ! -path './Protected/*' ! -path './Vault/*' ! -name .git ! -name ai-keys.conf ! -name .gui-url ! -name .DS_Store | sed 's#^\./##')
  fi | grep -v -E '^(build\.sh|build-mac\.sh|build\.ps1|build-downloads\.txt|tests-.*|\.github/.*|ventoy/.*|\.gitignore|\.gitattributes|.*\.example)$' \
     | while IFS= read -r p; do [ -f "$HERE/$p" ] && printf '%s\n' "$p"; done
  [ -d "$HERE/Tools/clamav-db" ] && (cd "$HERE" && find Tools/clamav-db -type f)
  return 0
}

copy_payload() {
  STAGE=copy
  local t
  guard_disk
  run diskutil mount "${DISK}s1" || die "The new stick couldn't be opened."
  M=$(field "$(dinfo "${DISK}s1")" "Mount Point")
  [ -n "$M" ] && [ -d "$M" ] || die "The new stick couldn't be opened."
  : > "$M/.metadata_never_index" 2>/dev/null   # keep Spotlight from indexing the stick
  mkdir -p "$M/.fseventsd" && : > "$M/.fseventsd/no_log" 2>/dev/null   # and the Mac from logging changes on it
  T="$M/Tools"; mkdir -p "$T/Windows" "$T/Mac" "$T/Linux" "$T/Pi" "$T/AI" "$T/Drivers" || die "The stick can't be written to."
  say "  Copying the rescue systems (this is the long part)"
  for f in HBCD_PE_x64.iso "$SYSRESC_ISO" rescuezilla-2.6.2-64bit.noble.iso; do say "    $f ($(human "$(fsize "$DL/$f")"))"; copy_one "$DL/$f" "$M/"; done
  unzip_to "$DL/mt86plus_9.20_x86_64.iso.zip" "$M"
  if [ -n "${WIN_ISO:-}" ]; then
    if [ -f "$WIN_ISO" ]; then say "    your Windows image"; copy_one "$WIN_ISO" "$M/Windows-install.iso"
    else say "    (WIN_ISO points at a file that isn't there; skipped)"; fi
  fi
  say "  Copying the tools"
  unzip_to "$DL/clamav-1.5.5.win.x64.zip" "$T/Windows/clamav-tmp"
  mkdir -p "$T/Windows/clamav"; mv "$T"/Windows/clamav-tmp/*/* "$T/Windows/clamav/" 2>> "$LOG" || die "Unpacking the Windows virus scanner failed."
  rm -rf "$T/Windows/clamav-tmp"   # our own empty unpacking folder
  unzip_to "$DL/testdisk-7.2.win64.zip" "$T/Windows/testdisk"; copy_one "$DL/7zr.exe" "$T/Windows/"
  for a in x86_64 aarch64; do   # portable Linux/Pi scanners: the scanner, the updater, their libraries and certificates
    t="$WORK/deb-$a"; mkdir -p "$t"
    (tar -xOf "$DL/clamav-1.5.5.linux.$a.deb" data.tar.gz | tar -xzf - -C "$t" './usr/local/bin/clamscan' './usr/local/bin/freshclam' './usr/local/lib/*.so.*' './usr/local/etc') >> "$LOG" 2>&1 \
      || die "Unpacking the Linux virus scanner failed."
    mkdir -p "$T/Linux/clamav-$a/bin" "$T/Linux/clamav-$a/lib"
    cp -L "$t/usr/local/bin/clamscan" "$t/usr/local/bin/freshclam" "$T/Linux/clamav-$a/bin/" 2>> "$LOG" \
      && cp -L "$t"/usr/local/lib/*.so.* "$T/Linux/clamav-$a/lib/" 2>> "$LOG" \
      && cp -RL "$t/usr/local/etc" "$T/Linux/clamav-$a/" 2>> "$LOG" || die "Copying the Linux virus scanner failed."
  done
  unzip_to "$DL/platform-tools-latest-windows.zip" "$T/Windows"
  unzip_to "$DL/platform-tools-latest-linux.zip" "$T/Linux"
  unzip_to "$DL/platform-tools-latest-darwin.zip" "$T/Mac"
  unzip_to "$DL/python-3.13.11-embed-amd64.zip" "$T/Windows/python"
  unzip_to "$DL/SDIO_Update.zip" "$T/Drivers/SDIO"
  copy_one "$DL/raspios_lite_arm64.img.xz" "$T/Pi/"
  for b in win-cpu-x64.zip ubuntu-x64.tar.gz ubuntu-arm64.tar.gz macos-arm64.tar.gz; do copy_one "$DL/llama-b13535-bin-$b" "$T/AI/"; done
  say "  Copying the offline AI"
  for f in "$DL"/qwen2.5-*.gguf; do
    case $(basename "$f") in qwen2.5-3b-*) [ "$SIZE" -ge 32 ] || continue;; esac
    copy_one "$f" "$T/AI/"; done
  say "  Copying Unbrick itself"
  repo_files > "$WORK/files.txt"
  (cd "$HERE" && tar -cf - -T "$WORK/files.txt") 2>> "$LOG" | (cd "$M" && tar -xof - 2>> "$LOG")
  # exFAT has no permissions or links, so tar's notes about those don't matter; check the files arrived
  while IFS= read -r p; do [ -f "$M/$p" ] || die "Copying Unbrick's own files failed ($p)."; done < "$WORK/files.txt"
  if [ -f "$HERE/ventoy/install-handsfree.sh" ]; then
    say "  Setting up hands-free repair"
    bash "$HERE/ventoy/install-handsfree.sh" "$M" "$SYSRESC_ISO" >> "$LOG" 2>&1 \
      || say "    hands-free repair: not set up; the stick still works by hand"
  fi
  copy_one "$DL/Unbrick.exe" "$M/"
  unzip_to "$DL/Unbrick-Mac.zip" "$M" soft
  [ -s "$DL/Unbrick-mac-intel.zip" ] && unzip_to "$DL/Unbrick-mac-intel.zip" "$M" soft
  echo "$SIZE" > "$M/stick-size.txt" || die "The stick can't be written to."
  # macOS tags every file it writes (com.apple.provenance); exFAT can't hold tags, so the Mac leaves a "._name"
  # helper file next to each one. They mean nothing to Windows, Linux or the boot menu: remove the ones we caused.
  find "$M" -name '._*' -type f -exec rm -f {} + 2>> "$LOG"
  sync
}

# ---------- main ----------
[ "${UNBRICK_BUILD_TEST:-}" = functions ] && return 0 2>/dev/null   # tests load the functions without running anything
[ $# -ge 1 ] || usage
PROTECTED=$(protected_disks)
if [ "$1" = list ]; then list_disks; exit 0; fi
SIZE=$1; shift
case $SIZE in 16|32|64) ;; *) say "The size must be 16, 32 or 64."; usage;; esac
DISK=""
while [ $# -gt 0 ]; do
  case $1 in
    --allow-disk-image) ALLOW_IMAGE=yes;;   # for testing: build into an attached disk image
    --boot-only)        BOOT_ONLY=yes;;     # for testing: write only the boot menu, copy nothing
    /dev/disk*|disk*)   DISK=${1#/dev/}; DISK=${DISK#r};;
    /dev/rdisk*)        DISK=${1#/dev/r};;
    *) say "I don't understand \"$1\"."; usage;;
  esac; shift
done
case $DISK in ''|disk[0-9]|disk[0-9][0-9]|disk[0-9][0-9][0-9]) ;;
  disk*s*) say "\"$DISK\" is one part of a drive; give the whole drive (${DISK%s*})."; exit 1;; *) say "\"$DISK\" isn't a drive name like disk4."; exit 1;; esac
if [ "$(id -u)" = 0 ] && [ -n "${SUDO_USER:-}" ]; then
  say "Please run this without sudo; it asks for your password only when it writes the stick."; exit 1; fi

# check the drive before spending an hour downloading
if [ -n "$DISK" ]; then
  r=$(why_not "$DISK"); [ -z "$r" ] || { say "Can't use $DISK: $r."; say ""; list_disks; exit 1; }
fi

say "Getting everything for the $SIZE GB stick (files already downloaded are reused)."
download_all
update_virus_definitions
[ -n "$DISK" ] || { say "Ready. To build the stick, plug it in and run:  ./build-mac.sh list   then   ./build-mac.sh $SIZE diskN"; exit 0; }

# the drive may have been swapped while we downloaded: check again, then confirm
r=$(why_not "$DISK"); [ -z "$r" ] || { say "Can't use $DISK: $r."; exit 1; }
INFO=$(dinfo "$DISK"); BYTES=$(disk_bytes "$INFO"); NAME=$(field "$INFO" "Device / Media Name")
layout $((BYTES / 512))
NEED=$(( DL_TOTAL / 100 * 105 + 300000000 ))
[ $BOOT_ONLY = yes ] || [ $(( (P1_END - P1_START + 1) * 512 )) -gt $NEED ] \
  || { say "$DISK ($(gb "$BYTES") GB) is too small for the $SIZE GB build, which needs about $(human "$NEED")."; exit 1; }
say ""
say "  $DISK   $NAME   $(gb "$BYTES") GB   ($(field "$INFO" "Protocol"))"
for v in $(diskutil list "$DISK" 2>/dev/null | sed -n "s#.* \(${DISK}s[0-9][0-9]*\)\$#\1#p"); do
  vn=$(field "$(dinfo "$v")" "Volume Name"); case $vn in ''|Not\ applicable*) continue;; esac; say "     holds: $vn"; done
say ""
say "EVERYTHING on $DISK will be erased. To go ahead, type:  $DISK $(gb "$BYTES")"
printf '> '
read -r ANSWER || ANSWER=""
norm() { printf '%s' "$1" | tr 'A-Z' 'a-z' | sed -e 's#/dev/##g' -e 's/gb//g' -e 's/[^a-z0-9]/ /g' | tr -s ' ' | sed 's/^ //;s/ $//'; }
[ "$(norm "$ANSWER")" = "$DISK $(gb "$BYTES")" ] || { say "That didn't match, so nothing was changed."; exit 1; }

[ -w "/dev/r$DISK" ] || SUDO=sudo
if [ -n "$SUDO" ]; then
  say "Your Mac password is needed to write to the stick."
  sudo -v || { say "No password given, so nothing was changed."; exit 1; }
fi
# the same stick must still be there (it could have been swapped while the password was typed)
r=$(why_not "$DISK"); [ -z "$r" ] || { say "Can't use $DISK: $r."; exit 1; }
I2=$(dinfo "$DISK")
[ "$(disk_bytes "$I2")" = "$BYTES" ] && [ "$(field "$I2" "Device / Media Name")" = "$NAME" ] \
  || { say "$DISK changed since you confirmed it, so nothing was changed. Run this again."; exit 1; }
WORK=$(mktemp -d "${TMPDIR:-/tmp}/unbrick-build.XXXXXX") || die "No room for scratch files."
prepare_ventoy
STAGE=disk
write_ventoy
if [ $BOOT_ONLY = yes ]; then guard_disk; run diskutil mount "${DISK}s1"; M=$(field "$(dinfo "${DISK}s1")" "Mount Point"); else copy_payload; fi
STAGE=done
USED=$(df -k "$M" | awk 'NR==2{print $3}')
EJECTED=yes
run diskutil eject "/dev/$DISK" || run diskutil unmountDisk "/dev/$DISK" || EJECTED=no
cleanup
say ""
[ $BOOT_ONLY = yes ] && { say "Done: only the boot menu was written to $DISK (test mode)."; exit 0; }
say "Done: the $SIZE GB Unbrick stick is built on $DISK ($(human $((USED * 1024))) used)."
if [ $EJECTED = yes ]; then say "You can unplug it."
else say "Something on this Mac (often antivirus) is still reading the stick: eject it in Finder before unplugging."; fi
say "Offline driver packs: on a Windows PC with internet, run Tools\\Drivers\\SDIO and choose 'Download $( [ "$SIZE" = 64 ] && echo all driver packs || echo network + chipset + storage packs )' to the stick."
log "done $DISK"
