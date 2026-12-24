#!/bin/bash
# Unbrick offline repair: runs INSIDE SystemRescue (the computer was started from the Unbrick stick), as root.
# Repairs the computer's installed systems from outside, while they are not running:
#   - every file system on the internal disks is checked, and repaired if it has errors (never the stick itself)
#   - Linux: the stick's Linux Scan & Fix runs inside the installed system (chroot), damaged packages are put
#     back (from Prepared/<computer>/debs when there is no internet), start-up files are rebuilt if broken
#   - Windows: the disk's error flag is cleared (Windows then checks it at next start), viruses are scanned
#     and quarantined, and the report says how to rebuild Windows' start-up files (BCD) in Hiren's
#   - Mac disks are never touched
# Writes a report to the stick (Reports/offline-repair-*.txt), then restarts after 30 s unless a key is pressed.
#
#   bash offline-repair.sh                 repair (safe fixes only)
#   MODE=scan bash offline-repair.sh       check and report only, change nothing
#   bash offline-repair.sh undo            put back what the last big disk repair changed (before that disk is used again)
# Other settings: NOREBOOT=1 (stay in SystemRescue), FULLSCAN=1 (virus-scan all of Windows, slow),
#   ALLOW_USB=1 (also repair USB disks), UNBRICK_DEVICES="/dev/x /dev/y" (only these; used by the tests),
#   HANDSFREE=1 (set by the stick's autorun: start countdown, guard against repairing in a loop).
export LC_ALL=C PATH="${PATH:+$PATH:}/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
[ "$(uname -s)" = Linux ] || { echo "Offline repair runs inside SystemRescue: start the computer from the Unbrick stick."; exit 1; }
[ "$(id -u)" = 0 ] || { echo "Offline repair needs root. In SystemRescue you already are; elsewhere use: sudo bash \"$0\""; exit 1; }
# Work in a private set of mounts: nothing we open is seen by other programs, and it all closes when we finish.
if [ -z "${UNBRICK_NS:-}" ] && unshare --mount true 2>/dev/null; then
  export UNBRICK_NS=1
  exec unshare --mount --propagation private bash "$(cd "$(dirname "$0")" && pwd)/$(basename "$0")" "$@"
fi
MODE=${MODE:-auto}; case $MODE in auto|scan) ;; *) MODE=scan;; esac   # anything unexpected: check only, never repair
STICK=${STICK:-$(cd "$(dirname "$0")/.." && pwd)}
SELF="$STICK/ScanAndFix/offline-repair.sh"
STAMP=$(date +%F_%H%M%S)
RDIR="$STICK/Reports"
if ! { mkdir -p "$RDIR" && touch "$RDIR/.w" && rm -f "$RDIR/.w"; } 2>/dev/null; then RDIR=/tmp/unbrick-reports; mkdir -p "$RDIR"; fi
REPORT="$RDIR/offline-repair-$STAMP.txt"; LOG="$RDIR/offline-repair-$STAMP.log"
QDIR="$STICK/Quarantine/offline-$STAMP"
WORK=/run/unbrick-offline; mkdir -p "$WORK"
exec 2>>"$LOG"            # technical messages go to the log file, never onto the screen
: > "$REPORT"
SUMMARY=""

# ---------- screen and report ----------
clean() { printf '%s' "$*" | tr -d '\000-\010\013-\037\177'; }   # no terminal control codes from names on the disks
say()   { local l; l=$(clean "$*"); printf '  %s\n' "$l"; printf '  %s\n' "$l" >> "$REPORT"; }
quiet() { printf '  %s\n' "$(clean "$*")" >> "$REPORT"; }                 # report only
step()  { printf '\n%s\n' "$*"; printf '\n%s\n' "$*" >> "$REPORT"; }
done_() { SUMMARY="$SUMMARY
  - $*"; }
logrun() { echo "+ $*" >> "$LOG"; "$@" >> "$LOG" 2>&1; }       # run a tool, its output goes to the log only

KEYFD=""
if [ -t 0 ]; then KEYFD=0; elif { exec 3</dev/tty; } 2>/dev/null; then KEYFD=3; fi
KEY=""
wait_key() {   # wait one second for a key; true if one was pressed (it is left in $KEY)
  KEY=""
  if [ -n "$KEYFD" ]; then read -r -s -n 1 -t 1 -u "$KEYFD" KEY && return 0; return 1; fi
  sleep 1; return 1
}

# ---------- tidy up whatever we mounted, whatever happens ----------
cleanup() {
  local m
  for m in $(findmnt -rn -o TARGET | grep "^$WORK/" | sort -r); do umount "$m" || umount -l "$m"; done
}
trap cleanup EXIT
trap 'echo; say "Stopped. Everything Unbrick opened has been closed again."; exit 1' INT TERM

# ---------- which disks are whose ----------
STICK_DISKS=" "
disks_of() {   # the whole disks (or loop files) a device sits on
  lsblk -nrspo NAME,TYPE "$1" 2>/dev/null | awk '$2=="disk"||$2=="loop"{print $1}' | sort -u
}
mark_stick() { local d; for d in $(disks_of "$1"); do STICK_DISKS="$STICK_DISKS$d "; done; }
is_stick() { local d; for d in $(disks_of "$1"); do case "$STICK_DISKS" in *" $d "*) return 0;; esac; done; return 1; }
is_usb() { local d; for d in $(disks_of "$1"); do [ "$(lsblk -dno TRAN "$d" 2>/dev/null | tr -d ' ')" = usb ] && return 0; done; return 1; }
FAILING=" "; HEALTHY=" "      # each disk is asked once
disk_failing() {   # SMART says the disk is dying: then nothing is written to it
  local d
  command -v smartctl >/dev/null || return 1
  for d in $(disks_of "$1"); do
    case "$FAILING" in *" $d "*) return 0;; esac
    case "$HEALTHY" in *" $d "*) continue;; esac
    if smartctl -H "$d" 2>/dev/null | grep -q -i -E 'result: *FAILED|FAILING_NOW'; then FAILING="$FAILING$d "; return 0; fi
    HEALTHY="$HEALTHY$d "
  done
  return 1
}
fstype() { local t; t=$(blkid -p -o value -s TYPE "$1" 2>/dev/null); [ -n "$t" ] || t=$(lsblk -dno FSTYPE "$1" 2>/dev/null | tr -d ' '); echo "$t"; }
size_of() { lsblk -dno SIZE "$1" 2>/dev/null | tr -d ' '; }

find_stick() {
  local s d
  s=$(findmnt -n -o SOURCE --target "$STICK" | head -1); [ -b "$s" ] && mark_stick "$s"
  for d in /dev/mapper/VentoyPart /dev/mapper/ventoy; do [ -b "$d" ] && mark_stick "$d"; done
  s=$(findmnt -n -o SOURCE /run/archiso/bootmnt | head -1); [ -b "$s" ] && mark_stick "$s"
  for d in $(blkid -o device -t LABEL=VTOYEFI) $(blkid -o device -t LABEL=Unbrick); do mark_stick "$d"; done
}

# ---------- undo the last big disk repair ----------
undo_last() {
  local d f s uuid pu dev hits seen="" bad=""
  for d in $(ls -1d "$STICK/Undo/offline-repair"/*/ /tmp/unbrick-undo/*/ 2>/dev/null | tr ' ' '\001' | awk -F/ '{print $(NF-1) "/" $0}' | sort -r | cut -d/ -f2-); do
    d=$(printf '%s' "$d" | tr '\001' ' ')
    for f in "$d"*.e2undo; do
      [ -f "$f" ] || continue
      s=${f##*/}; s=${s%.e2undo}; uuid=""; pu=""; read -r uuid pu < "${f%.e2undo}.txt"
      # the stick may have repaired several computers: only a disk that is here, and only when there is no doubt which one
      hits=$(for dev in $(blkid -o device -t UUID="$uuid" 2>/dev/null); do [ -z "$pu" ] || [ "$(blkid -o value -s PARTUUID "$dev")" = "$pu" ] && echo "$dev"; done)
      [ -n "$uuid" ] && [ -n "$hits" ] || continue
      seen=yes
      if [ "$(printf '%s\n' "$hits" | wc -l)" != 1 ]; then say "Two disks look the same ($(echo $hits)): one is a copy. Unplug the one that wasn't repaired and try again."; bad=yes; continue; fi
      if findmnt -n -S "$hits" >/dev/null; then say "$hits is in use, so nothing was put back on it. Start the computer from the Unbrick stick and try again."; bad=yes; continue; fi
      if logrun e2undo "$f" "$hits"; then mv "$f" "$f.undone"; say "$(date +%H:%M:%S) FIXED $hits is back as it was before the repair of $(basename "$d" | cut -c1-10)."
      else say "$hits has been used since the repair, so the old state no longer fits it. Nothing was changed."; bad=yes; fi
    done
    [ -z "$seen" ] || break      # one repair at a time, the newest first
  done
  [ -n "$seen" ] || say "Nothing to undo on this computer."
  [ -z "$bad" ]
}
if [ "${1:-}" = undo ]; then undo_last; exit; fi

# ---------- start ----------
clear 2>/dev/null
setterm --blank 0 --powerdown 0 2>/dev/null
cat <<EOF

  ==============================================
     UNBRICK  -  $([ "$MODE" = scan ] && echo checking || echo repairing) this computer
  ==============================================
EOF

machine_tag() { { cat /sys/class/dmi/id/product_uuid /sys/class/dmi/id/board_serial; lsblk -dnro SERIAL,SIZE -e 7,11; } 2>/dev/null | sha256sum | cut -c1-12; }
MARK="$STICK/Reports/.offline-last-run"
if [ "${HANDSFREE:-0}" = 1 ]; then
  # Stop a repair loop: a stick left in means the computer starts Unbrick again after the restart.
  now=$(date +%s); read -r last tag < "$MARK" 2>/dev/null
  case $last in ""|*[!0-9]*) last="";; esac   # only a plain number (the file is read as arithmetic below)
  if [ -n "$last" ] && [ "$tag" = "$(machine_tag)" ] && [ $((now - last)) -ge 0 ] && [ $((now - last)) -lt 1200 ]; then
    echo
    echo "  Unbrick already repaired this computer a few minutes ago."
    echo "  Take the stick out, then the computer starts normally."
    echo "  The report is on the stick in the Reports folder."
    for s in $(seq 30 -1 1); do
      printf '\r  Switching off in %2d s. Press any key to stay in SystemRescue instead. ' "$s"
      if wait_key; then echo; echo "  Staying in SystemRescue."; exit 0; fi
    done
    echo; sync; systemctl poweroff || poweroff; exit 0
  fi
  echo
  echo "  Unbrick will check this computer's disks and repair what it safely can."
  echo "  Your files are not deleted. Viruses are locked away, not destroyed."
  echo
  for s in $(seq 10 -1 1); do
    printf '\r  Starting in %2d s.  Press S to only check (change nothing), any other key to cancel. ' "$s"
    if wait_key; then
      echo
      case "$KEY" in
        s|S) MODE=scan; echo "  Check only: nothing will be changed."; break;;
        *)   echo "  Cancelled. Nothing was changed. SystemRescue is ready to use."
             echo "  To start the repair later, type:  bash \"$SELF\""; rm -f "$REPORT"; exit 0;;
      esac
    fi
  done
  echo
fi

quiet "=== Unbrick offline repair, $(date) ==="
[ "$MODE" = scan ] && say "Check only: nothing on this computer will be changed."
[ "$RDIR" = /tmp/unbrick-reports ] && say "Note: the stick can't be written to, so this report is kept in SystemRescue's memory ($REPORT) and is lost at restart."

# Which system the person picked in the boot menu (Windows Recover, macOS Recover, Linux Recover). Empty = all.
UNBRICK_OS=${UNBRICK_OS:-$(sed -n 's/.*unbrick\.os=\([a-z]*\).*/\1/p' /proc/cmdline 2>/dev/null)}
case "$UNBRICK_OS" in windows|macos|linux) ;; *) UNBRICK_OS="";; esac
wants() { [ -z "$UNBRICK_OS" ] || [ "$UNBRICK_OS" = "$1" ]; }
MACS=""

# ---------- 1. find the disks ----------
step "Step 1 of 5: Looking for this computer's disks"
find_stick
if [ -n "${UNBRICK_DEVICES:-}" ]; then
  CANDS=$UNBRICK_DEVICES
else
  CANDS=$(lsblk -nrpo NAME,TYPE | awk '$2=="part"||$2=="lvm"||$2=="crypt"||$2=="disk"||$2=="md"||$2~/^raid/{print $1}')
fi
LIST=""
for dev in $CANDS; do
  [ -b "$dev" ] || continue
  is_stick "$dev" && continue
  case "$dev" in /dev/zram*|/dev/sr*|/dev/fd*) continue;; esac
  if [ -z "${UNBRICK_DEVICES:-}" ] && lsblk -dno TYPE "$dev" | grep -q loop; then continue; fi
  t=$(fstype "$dev"); [ -n "$t" ] || continue
  if is_usb "$dev" && [ "${ALLOW_USB:-0}" != 1 ]; then quiet "$dev ($t) is on a USB drive: left alone (only internal disks are repaired)"; continue; fi
  if findmnt -n -S "$dev" >/dev/null; then quiet "$dev is in use by SystemRescue: left alone"; continue; fi
  LIST="$LIST $dev"
done
if [ -z "$LIST" ]; then
  say "No internal disks with anything on them were found."
  say "If this computer has a disk, the computer may not see it: check the cable, or the disk may have failed."
  done_ "No internal disks found"
fi
for dev in $LIST; do say "found $dev: $(size_of "$dev"), $(fstype "$dev")"; done

# ---------- 2. check file systems ----------
step "Step 2 of 5: Checking each disk for errors (a big disk can take a few minutes)"
HIBERNATED=" "; NTFS_FIXED=" "; NTFS_RO=" "   # NTFS_RO: Windows disks only looked at (state unknown)
# A system that is asleep (hibernated) still has its open files in memory: changing any of its disks now would
# scramble them when it wakes up. So look for that first, before anything is repaired.
SLEEP_LINUX=""; SLEEP_WIN=""
for dev in $LIST; do case $(fstype "$dev") in
  swsuspend) SLEEP_LINUX=yes;;
  ntfs) command -v ntfs-3g.probe >/dev/null && { logrun ntfs-3g.probe --readwrite "$dev"; [ $? = 14 ] && SLEEP_WIN=yes; };;
esac; done
if [ -n "$SLEEP_LINUX" ]; then say "The Linux on this computer is asleep (hibernated), so its disks are only looked at. Start it, shut it down fully, then run this again."
  done_ "Linux was hibernated: only checked, nothing on its disks was changed"; fi
asleep() {   # $1 file system type: could this disk belong to a hibernated system?
  case $1 in ntfs) [ -n "$SLEEP_WIN" ];; vfat|exfat) [ -n "$SLEEP_WIN$SLEEP_LINUX" ];; *) [ -n "$SLEEP_LINUX" ];; esac
}
NOTOUCH=" "     # disks where a big repair cost many files: left exactly as they are now, so that it can still be undone
big_repair() {   # $1 dev. The safe repair wasn't enough: this one can lose files, so what it overwrites is kept first.
  local dev=$1 d u="" need rc out="$WORK/fsck.out" lost found
  need=$(( $(blockdev --getsize64 "$dev" 2>/dev/null || stat -Lc %s "$dev" || echo 0) / 10485760 ))   # a tenth of the disk, between 50 MB and 1 GB
  [ "$need" -lt 1024 ] || need=1024; [ "$need" -gt 50 ] || need=50
  for d in "$STICK/Undo/offline-repair/$STAMP" "/tmp/unbrick-undo/$STAMP"; do
    mkdir -p "$d" 2>/dev/null || continue
    if [ "$(df -Pm "$d" | awk 'NR==2{print $4}')" -ge "$need" ] && : > "$d/${dev##*/}.txt"; then u="$d/${dev##*/}.e2undo"; break; fi
    rmdir "$d" 2>/dev/null
  done
  if [ -z "$u" ]; then
    say "$dev: needs a bigger repair, but there is no room on the stick to keep a way back, so it was not done. Free $need MB on the stick and run this again."
    done_ "$dev: repair incomplete (free $need MB on the stick, then run this again)"; return; fi
  echo "$(blkid -p -o value -s UUID "$dev") $(blkid -o value -s PARTUUID "$dev")" > "$d/${dev##*/}.txt"
  e2fsck -f -y -z "$u" "$dev" > "$out" 2>&1; rc=$?
  if [ $rc -ge 8 ]; then   # the way back ran out of room (or this e2fsck can't keep one). Half a repair is the worst of all: finish it
    rm -f "$u" "${u%.e2undo}.txt"; rmdir "$d" 2>/dev/null; u=""; e2fsck -f -y "$dev" >> "$out" 2>&1; rc=$?; fi
  cat "$out" >> "$LOG"
  if [ $rc -ge 4 ]; then say "$dev: could not be fully repaired. Copy it with Rescuezilla or ddrescue before trying more."; done_ "$dev: repair incomplete"; return; fi
  lost=$(grep -c "^Entry '.*Clear? yes" "$out"); found=$(grep -c 'Connect to /lost+found? yes' "$out")
  if [ $((lost + found)) = 0 ]; then say "$dev: repaired"; done_ "Repaired the file system on $dev"
  else
    say "$dev: repaired, but $lost damaged files or folders could not be saved, and $found lost their names (they are in the lost+found folder on that disk)."
    done_ "Repaired the file system on $dev ($lost files or folders could not be saved, $found are in lost+found)"
  fi
  [ -n "$u" ] || return
  quiet "  What this repair overwrote is kept in ${u#$STICK/}. To put it back, before anything else uses this disk:  bash \"$SELF\" undo"
  if [ $((lost + found)) -gt 200 ]; then NOTOUCH="$NOTOUCH$dev "
    say "  That is a lot, so nothing more is changed on this disk now. Look at your files first."; fi
}
check_fs() {   # $1 dev, $2 type. Repairs only in automatic mode, only on healthy disks, never while mounted.
  local dev=$1 t=$2 rc can=yes tool=""
  case $t in ext2|ext3|ext4) tool=e2fsck;; xfs) tool=xfs_repair;; btrfs) tool=btrfs;; vfat) tool=fsck.fat;; esac
  if [ -n "$tool" ] && ! command -v "$tool" >/dev/null; then say "$dev: $t could not be checked (the checking tool is missing here)"; done_ "$dev could not be checked"; return; fi
  [ "$MODE" = auto ] || can=no
  if disk_failing "$dev" || asleep "$t"; then can=no; fi
  case $t in
    ext2|ext3|ext4)
      logrun e2fsck -f -n "$dev"; rc=$?
      [ $rc -eq 0 ] && { say "$dev: no errors"; return; }
      # 8 alone: couldn't look. With 4 in it (12): so damaged that the check gave up half way, so it does need repairing
      [ $rc -ge 8 ] && [ $((rc & 4)) = 0 ] && { say "$dev: could not be checked here (it may be in use); left as it is"; done_ "$dev could not be checked"; return; }
      # looking only: a computer that was just switched off has unfinished writes, which it completes by itself at the next start
      if [ $can = no ] && command -v dumpe2fs >/dev/null && dumpe2fs -h "$dev" 2>/dev/null | grep -q needs_recovery; then
        say "$dev: has errors, or was only switched off without shutting down (the check can't tell without repairing it)"; done_ "$dev was not shut down cleanly: it may need repairing"; return; fi
      if [ $can = no ]; then say "$dev: has errors (not repaired$([ "$MODE" = scan ] && echo ': check only'))"; done_ "$dev has file system errors"; return; fi
      say "$dev: has errors, repairing..."
      logrun e2fsck -f -p "$dev"; rc=$?
      if [ $rc -lt 4 ]; then say "$dev: repaired"; done_ "Repaired the file system on $dev"; else big_repair "$dev"; fi;;
    xfs)
      logrun xfs_repair -n "$dev"; rc=$?
      [ $rc -eq 0 ] && { say "$dev: no errors"; return; }
      if [ $can = no ]; then say "$dev: has errors (not repaired)"; done_ "$dev has file system errors"; return; fi
      say "$dev: has errors, repairing..."
      logrun xfs_repair "$dev"; rc=$?
      if [ $rc -eq 2 ]; then   # unfinished journal: replay it by mounting once, then repair (never throw it away)
        mkdir -p "$WORK/xfs"; logrun mount -t xfs "$dev" "$WORK/xfs" && logrun umount "$WORK/xfs"
        logrun xfs_repair "$dev"; rc=$?
      fi
      [ $rc -eq 0 ] && { say "$dev: repaired"; done_ "Repaired the file system on $dev"; } || { say "$dev: could not be repaired automatically. Copy it before trying more."; done_ "$dev: repair incomplete"; };;
    btrfs)
      logrun btrfs check --readonly "$dev"; rc=$?
      [ $rc -eq 0 ] && { say "$dev: no errors"; return; }
      say "$dev: has errors. Btrfs repair can lose data, so Unbrick does not run it. Copy the files off first."
      done_ "$dev (btrfs) has errors: copy your files off, then repair";;
    vfat)
      logrun fsck.fat -n "$dev"; rc=$?
      [ $rc -eq 0 ] && { say "$dev: no errors"; return; }
      if [ $can = no ]; then say "$dev: has errors (not repaired)"; done_ "$dev has file system errors"; return; fi
      logrun fsck.fat -a -w "$dev"; logrun fsck.fat -n "$dev"
      [ $? -eq 0 ] && { say "$dev: repaired"; done_ "Repaired the file system on $dev"; } || { say "$dev: some errors remain"; done_ "$dev: repair incomplete"; };;
    ntfs)
      # ntfsfix writes even to a hibernated Windows (it empties the journal), so it only ever runs when the probe
      # positively says "not hibernated, just marked unclean or damaged"
      if ! command -v ntfs-3g.probe >/dev/null; then NTFS_RO="$NTFS_RO$dev "
        say "$dev: Windows disk; its state can't be checked here, so Unbrick only looks at it"; return; fi
      logrun ntfs-3g.probe --readwrite "$dev"; rc=$?
      case $rc in
        0)  say "$dev: no errors flagged";;
        14) HIBERNATED="$HIBERNATED$dev "
            say "$dev: Windows is hibernated or used Fast Startup. Unbrick only looks at it, so open work isn't lost.";;
        13|15)
            if [ $can = no ]; then NTFS_RO="$NTFS_RO$dev "; say "$dev: marked as damaged (not repaired)"; done_ "$dev (Windows disk) is marked damaged"; return; fi
            if logrun ntfsfix "$dev"; then NTFS_FIXED="$NTFS_FIXED$dev "; say "$dev: error flag cleared; Windows will check this disk fully at its next start"
              done_ "Cleared the error state on $dev (Windows checks it at next start: let it finish)"
            else NTFS_RO="$NTFS_RO$dev "; say "$dev: could not be fixed from here. In Hiren's, run: chkdsk X: /f (X = this disk's letter)"; done_ "$dev: needs chkdsk in Hiren's"; fi;;
        *)  NTFS_RO="$NTFS_RO$dev "
            say "$dev: Windows disk that can't be opened safely for repair (it may be in use); Unbrick only looks at it"
            done_ "$dev (Windows disk): only checked; if Windows won't start, run chkdsk X: /f in Hiren's";;
      esac;;
    *) say "$dev: $t (no check needed)";;
  esac
}
for dev in $LIST; do
  t=$(fstype "$dev")
  if disk_failing "$dev"; then say "WARNING: the disk holding $dev reports it is failing. Nothing is written to it."
    say "  Copy your files off first (Rescuezilla, or ddrescue), then replace the disk."; done_ "A disk is failing: copy your files off and replace it"; fi
  case $t in
    apfs|hfsplus|hfs) MACS="$MACS$dev "; say "$dev: Mac disk. Unbrick never changes Mac disks from here (use Mac - Scan and Fix on the Mac)."; continue;;
    crypto_LUKS)      say "$dev: encrypted (locked). Skipped: unlock it by hand with cryptsetup to have it checked."; done_ "$dev is encrypted (locked): not checked"; continue;;
    BitLocker)        say "$dev: Windows disk locked with BitLocker. Skipped. That is normal; if Windows won't start, repair it in Hiren's with your recovery key."; done_ "$dev is locked with BitLocker: not checked"; continue;;
    swap|swsuspend|LVM2_member|linux_raid_member|zfs_member|iso9660|udf) continue;;
  esac
  check_fs "$dev" "$t"
done

# ---------- 3. find installed systems ----------
step "Step 3 of 5: Looking for installed systems"
LINUX=""; WINDOWS=""; BCD_OK=""; BCD_BAD=""; EFI_WIN=""
n=0
ro_mount() {   # $1 dev, $2 type, $3 dir, [$4 btrfs subvolume]: read-only, and never replays journals
  case $2 in
    ntfs)      ntfs-3g -o ro "$1" "$3" || mount -t ntfs3 -o ro "$1" "$3";;
    ext3|ext4) mount -t "$2" -o ro,noload "$1" "$3";;
    xfs)       mount -t xfs -o ro,norecovery "$1" "$3";;
    btrfs)     mount -t btrfs -o ro,rescue=nologreplay${4:+,subvol=$4} "$1" "$3" || mount -t btrfs -o ro,nologreplay${4:+,subvol=$4} "$1" "$3";;
    f2fs)      mount -t f2fs -o ro,norecovery "$1" "$3";;
    *)         mount -o ro "$1" "$3";;
  esac
}
is_regf() { [ "$(head -c 4 "$1" 2>/dev/null)" = regf ]; }   # a Windows registry file (the BCD is one)
for dev in $LIST; do
  t=$(fstype "$dev")
  case $t in ext2|ext3|ext4|xfs|btrfs|ntfs|vfat|f2fs) ;; *) continue;; esac
  subs=""; [ "$t" = btrfs ] && subs="@ root @root @rootfs"
  for sv in "" $subs; do
    n=$((n+1)); m="$WORK/look$n"; mkdir -p "$m"
    ro_mount "$dev" "$t" "$m" "$sv" || { rmdir "$m"; [ -z "$sv" ] && quiet "$dev: could not be opened to look inside"; continue; }
    if [ -f "$m/etc/os-release" ] || [ -L "$m/etc/os-release" ] || [ -f "$m/usr/lib/os-release" ]; then
      if [ -d "$m/System/Library/CoreServices" ]; then say "$dev: Mac system: not touched"; umount "$m"; continue; fi
      name=$( (cat "$m/usr/lib/os-release" "$m/etc/os-release" 2>/dev/null) | sed -n 's/^PRETTY_NAME=//p' | tail -1 | tr -d '"')
      say "Linux found on $dev${sv:+ (subvolume $sv)}: ${name:-unknown Linux}"
      LINUX="$LINUX $dev|$t|$sv"
    elif [ -d "$m/Windows/System32" ] || [ -d "$m/WINDOWS/system32" ] || [ -d "$m/Windows/system32" ]; then
      say "Windows found on $dev ($(size_of "$dev"))"
      WINDOWS="$WINDOWS $dev"
      for b in "$m/Boot/BCD" "$m/boot/BCD"; do [ -f "$b" ] && { is_regf "$b" && BCD_OK="$BCD_OK $dev" || BCD_BAD="$BCD_BAD $dev"; }; done
    elif [ -d "$m/System/Library/CoreServices" ]; then say "$dev: Mac system: not touched"
    elif [ "$t" = vfat ] && { [ -d "$m/EFI/Microsoft/Boot" ] || [ -d "$m/EFI/MICROSOFT/BOOT" ]; }; then
      EFI_WIN="$EFI_WIN $dev"
      b=$(ls "$m"/EFI/Microsoft/Boot/BCD "$m"/EFI/MICROSOFT/BOOT/BCD 2>/dev/null | head -1)
      if [ -n "$b" ] && is_regf "$b" && [ -n "$(ls "$m"/EFI/Microsoft/Boot/bootmgfw.efi "$m"/EFI/MICROSOFT/BOOT/BOOTMGFW.EFI 2>/dev/null)" ]
      then BCD_OK="$BCD_OK $dev"; else BCD_BAD="$BCD_BAD $dev"; fi
    elif [ "$t" = ntfs ] && { [ -f "$m/Boot/BCD" ] || [ -f "$m/bootmgr" ]; }; then
      [ -f "$m/Boot/BCD" ] && is_regf "$m/Boot/BCD" && BCD_OK="$BCD_OK $dev" || BCD_BAD="$BCD_BAD $dev"
    fi
    umount "$m"; rmdir "$m"
    case "$LINUX" in *" $dev|"*) break;; esac
  done
done
[ -z "$LINUX$WINDOWS" ] && { say "No installed Linux or Windows was found on the internal disks."; done_ "No installed system found"; }

# ---------- 4. Linux ----------
step "Step 4 of 5: Repairing Linux"
[ -z "$LINUX" ] && say "(no Linux on this computer)"
resolve_spec() {   # an fstab "what" to a device, only by stable names (UUID/LABEL/PARTUUID or /dev/mapper, /dev/disk)
  case $1 in
    UUID=*|LABEL=*|PARTUUID=*|PARTLABEL=*) findfs "$1" 2>/dev/null;;
    /dev/mapper/*|/dev/disk/*) readlink -f "$1";;
    *) return 1;;
  esac
}
in_target() {   # run a command inside the installed Linux, under its own computer name
  if command -v unshare >/dev/null; then
    unshare --uts /bin/sh -c 'echo "$1" > /proc/sys/kernel/hostname; shift; exec chroot "$@"' sh "$H" "$T" \
      /usr/bin/env -i PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin HOME=/root TERM=linux LANG=C.UTF-8 MODE="$MODE" "$@"
  else
    chroot "$T" /usr/bin/env -i PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin HOME=/root TERM=linux LANG=C.UTF-8 MODE="$MODE" "$@"
  fi
}
# Manuals and translations that aren't there were left out on purpose (Ubuntu Minimal, Armbian, localepurge): not damage.
damaged_pkgs() {   # packages whose files are missing or changed, checked from outside (works even if the system can't run)
  local f p div
  div=$(sed -n '1~3p;2~3p' "$T/var/lib/dpkg/diversions" 2>/dev/null)
  for f in "$T"/var/lib/dpkg/info/*.md5sums; do
    [ -f "$f" ] || continue
    p=$(basename "$f" .md5sums); p=${p%%:*}
    (cd "$T" && md5sum -c --quiet "$f" 2>&1) | sed -n 's/^\(md5sum: \)\{0,1\}\(.*\): \(FAILED.*\|No such file.*\)$/\2/p' |
      while IFS= read -r path; do
        case $path in usr/share/doc/*|usr/share/man/*|usr/share/locale/*|usr/share/info/*|usr/share/help/*|usr/share/lintian/*|usr/share/gnome/help/*|usr/share/omf/*|usr/share/doc-base/*|usr/share/bug/*)
          [ -e "$T/$path" ] || continue;; esac
        if [ -n "$div" ] && printf '%s\n' "$div" | grep -q -x -F "/$path"; then continue; fi
        echo "$p"; break
      done
  done | sort -u
}
boot_problem=""
initramfs_ok() {   # exists, a sensible size, a known format, and (if compressed) not cut short
  local f=$1 magic
  [ -s "$f" ] || return 1
  [ "$(wc -c < "$f")" -gt 524288 ] || return 1
  magic=$(head -c 6 "$f" | od -An -tx1 | tr -d ' \n')
  case $magic in
    1f8b*)        gzip -t "$f";;
    28b52ffd*)    ! command -v zstd >/dev/null || zstd -q -t --long=31 "$f";;
    fd377a585a00) xz -t "$f";;
    303730373031|303730373032|02214c18*|5d0000*|894c5a4f*|425a68*) return 0;;
    *) return 1;;
  esac
}
repair_linux() {   # $1 dev, $2 type, $3 btrfs subvolume
  local dev=$1 t=$2 sv=$3 rw=rw opts what mp fst fopts dev2 sub bad p f have=0 missing="" works=yes scanrep ver kv kernels need_initrd="" grubcfg unopened="" grc
  n=$((n+1)); T="$WORK/linux$n"; mkdir -p "$T"
  { [ "$MODE" = scan ] || disk_failing "$dev" || asleep "$t"; } && rw=ro
  case "$NOTOUCH" in *" $dev "*) rw=ro;; esac
  opts=$rw${sv:+,subvol=$sv}
  if [ $rw = ro ]; then ro_mount "$dev" "$t" "$T" "$sv"; else mount -o "$opts" "$dev" "$T"; fi
  if [ $? != 0 ]; then say "$dev: could not be opened. Skipped."; done_ "$dev: Linux could not be opened"; return; fi
  H=$(head -n1 "$T/etc/hostname" 2>/dev/null | tr -cd 'A-Za-z0-9._-' | sed 's/^[.-]*//'); H=${H:-linux}
  say "Linux \"$H\" on $dev opened$([ $rw = ro ] && echo ' (look only)')"
  # its other parts listed in its own fstab: /usr, /var, /boot and the EFI partition
  for want in /usr /var /boot /efi /boot/efi /boot/firmware; do
    line=$(awk -v w="$want" '$1 !~ /^#/ && $2 == w {print; exit}' "$T/etc/fstab" 2>/dev/null)
    [ -n "$line" ] || continue
    set -- $line; what=$1; mp=$2; fst=$3; fopts=$4
    case $fst in swap|none|tmpfs|nfs*|cifs|autofs) continue;; esac
    dev2=$(resolve_spec "$what") || { quiet "  $mp: named by a device name that can change; not opened"; unopened="$unopened $mp"; continue; }
    [ -b "$dev2" ] || { say "  $mp: its disk ($what) is missing"; unopened="$unopened $mp"; done_ "Linux on $dev: the disk for $mp is missing"; continue; }
    is_stick "$dev2" && continue
    sub=$(printf '%s' "$fopts" | tr ',' '\n' | sed -n 's/^subvol=//p' | head -1)
    [ -d "$T$mp" ] || { [ $rw = rw ] && mkdir -p "$T$mp"; }
    if [ $rw = ro ] || disk_failing "$dev2" || case "$NOTOUCH" in *" $dev2 "*) true;; *) false;; esac; then ro_mount "$dev2" "$(fstype "$dev2")" "$T$mp" "$sub"; else mount -o "rw${sub:+,subvol=$sub}" "$dev2" "$T$mp"; fi \
      && quiet "  $mp opened from $dev2" || { say "  $mp ($dev2) could not be opened"; unopened="$unopened $mp"; }
  done
  # with /usr or /var not there, everything looks damaged and repairs would land in the wrong place
  case "$unopened " in *" /usr "*|*" /var "*)
    say "  Part of this Linux (${unopened# }) is on a disk that couldn't be opened here, so nothing was checked or repaired in it."
    done_ "Linux \"$H\": not checked, because${unopened} couldn't be opened"
    for f in $(findmnt -rn -o TARGET | grep -E "^$T(/|\$)" | sort -r); do umount "$f" || umount -l "$f"; done
    return;; esac
  # what a running system needs: devices, processes, kernel info; a private /run; the stick at /run/unbrick
  for d in dev proc sys run; do [ -d "$T/$d" ] || { [ $rw = rw ] && mkdir -p "$T/$d"; }; done
  mount --bind /dev "$T/dev" && mount --bind /dev/pts "$T/dev/pts"
  mount -t proc proc "$T/proc"
  mount --rbind /sys "$T/sys" && mount --make-rslave "$T/sys"
  mount -t tmpfs -o mode=0755 tmpfs "$T/run" && mkdir -p "$T/run/unbrick" && mount --bind "$STICK" "$T/run/unbrick"
  if [ -s /etc/resolv.conf ]; then   # let it use SystemRescue's internet connection, without editing its files
    if [ -L "$T/etc/resolv.conf" ]; then
      f=$(readlink "$T/etc/resolv.conf"); case $f in /run/*|../run/*|../../run/*) f="/run/${f#*run/}"; mkdir -p "$T$(dirname "$f")"; cp /etc/resolv.conf "$T$f";; esac
    elif [ -f "$T/etc/resolv.conf" ]; then mount --bind /etc/resolv.conf "$T/etc/resolv.conf"; fi
  fi
  in_target /bin/sh -c 'exit 0' || works=no
  [ $works = no ] && say "  This Linux can't run programs right now (its core files are damaged)."

  # (a) damaged packages, put back from the copies stored on the stick when the computer was healthy
  if [ -d "$T/var/lib/dpkg/info" ]; then
    say "  Checking every installed file against its package (takes a minute or two)..."
    bad=$(damaged_pkgs)
    if [ -z "$bad" ]; then say "  All system files match their packages."
    else
      set -- $bad
      if [ $# -le 12 ]; then say "  Damaged or missing files in: $*"
      else say "  Damaged or missing files in $# packages, including: $(echo $bad | cut -d' ' -f1-12)"; quiet "  all of them: $(echo $bad)"; fi
      PD="$STICK/Prepared/$H/debs"
      if [ $rw = ro ]; then say "  (not repaired: look only)"; done_ "Linux \"$H\": damaged packages: $(echo $bad)"
      elif [ -d "$PD" ]; then
        for p in $bad; do
          f=$(ls "$PD/${p}_"*.deb 2>/dev/null | tail -1)
          [ -n "$f" ] || { missing="$missing $p"; continue; }
          if [ $works = yes ] && in_target dpkg -i --force-confold --force-confdef "/run/unbrick/Prepared/$H/debs/$(basename "$f")" </dev/null >>"$LOG" 2>&1; then have=$((have+1))
          elif command -v bsdtar >/dev/null && bsdtar -xOf "$f" 'data.tar*' 2>>"$LOG" | bsdtar -xpf - -C "$T" 2>>"$LOG"; then have=$((have+1))   # can't run: unpack the files directly
          else missing="$missing $p"; fi
        done
        [ $have -gt 0 ] && { say "  Put back $have package(s) from the copies on the stick."; done_ "Linux \"$H\": restored $have damaged package(s) offline"; }
        [ $works = no ] && in_target /bin/sh -c 'exit 0' && { works=yes; say "  This Linux can run programs again."; }
      else missing=$bad; quiet "  No stored copies for this computer on the stick (run Prepare on it while it is healthy)."; fi
      [ -n "$missing" ] && quiet "  Left for Scan & Fix (needs internet):$missing"
    fi
  fi

  # (b) the stick's own Linux Scan & Fix, run inside the installed system
  if [ $works = yes ] && [ -x "$T/bin/bash" -o -x "$T/usr/bin/bash" ]; then
    say "  Running Unbrick's Linux Scan & Fix inside it ($( [ "$MODE" = scan ] && echo 'check only' || echo 'safe fixes' ))..."
    # its own report keeps every line; the screen skips raw shell error lines
    in_target bash "/run/unbrick/ScanAndFix/Linux and Pi - Scan and Fix.sh" </dev/null 2>>"$LOG" | sed -u -e '/: line [0-9]*: /d' -e 's/^/    /'
    scanrep=$(ls -t "$STICK/Reports/$H-"*.txt 2>/dev/null | head -1)
    [ -n "$scanrep" ] && { quiet "  Full Scan & Fix report: Reports/$(basename "$scanrep")"; done_ "Linux \"$H\": Scan & Fix ran (report: Reports/$(basename "$scanrep"))"; }
    left=$(damaged_pkgs | wc -l | tr -d ' ')
    [ "$left" != 0 ] && [ $rw = rw ] && { say "  $left package(s) still damaged: connect to the internet and run Unbrick again."; done_ "Linux \"$H\": $left package(s) still damaged (needs internet)"; }
  else
    say "  Scan & Fix could not run inside it."; done_ "Linux \"$H\": too damaged to run Scan & Fix; copy your files off"
  fi

  # (c) start-up files: kernel, initramfs, GRUB menu
  # (not judged when /boot couldn't be opened: it would only look empty)
  if case "$unopened " in *" /boot "*) true;; *) false;; esac; then
    say "  Start-up files not checked: /boot couldn't be opened."; done_ "Linux \"$H\": start-up files not checked"
    sync; for f in $(findmnt -rn -o TARGET | grep -E "^$T(/|\$)" | sort -r); do umount "$f" || umount -l "$f"; done
    return; fi
  kernels=""; need_initrd=""
  for kv in $(ls "$T/boot" 2>/dev/null | sed -n 's/^vmlinuz-//p'); do
    case $kv in *.old|*.bak) continue;; esac
    kernels="$kernels $kv"
    f=""
    for c in "$T/boot/initrd.img-$kv" "$T/boot/initramfs-$kv.img" "$T/boot/initrd-$kv" "$T/boot/initramfs-$kv"; do [ -e "$c" ] && f=$c; done
    [ -z "$f" ] && [ "$kv" = linux ] && f="$T/boot/initramfs-linux.img"
    if [ -z "$f" ] || ! initramfs_ok "$f"; then need_initrd="$need_initrd $kv"; fi
  done
  # Raspberry Pi (kernel8.img), systemd-boot and others keep the kernel under another name or folder
  if [ -z "$kernels" ] && [ -n "$(ls -d "$T"/lib/modules/* "$T"/usr/lib/modules/* 2>/dev/null)" ] &&
     [ -z "$(find "$T/boot" "$T/efi" -maxdepth 6 \( -iname 'vmlinu*' -o -iname 'kernel*' -o -name 'linux*' -o -name 'bzImage*' -o -name 'Image*' -o -name 'uImage*' -o -ipath '*/EFI/Linux/*.efi' \) ! -type d 2>/dev/null | head -1)" ]; then
    say "  No Linux kernel in /boot: this computer can't start Linux."; done_ "Linux \"$H\": kernel missing from /boot"; boot_problem=yes
  fi
  grubcfg=""; for c in "$T/boot/grub/grub.cfg" "$T/boot/grub2/grub.cfg"; do [ -d "$(dirname "$c")" ] && grubcfg=$c && break; done
  # an empty grub folder can be left over on a computer that starts another way (systemd-boot, a Pi)
  [ -n "$grubcfg" ] && [ ! -e "$grubcfg" ] && [ -z "$(ls -d "${grubcfg%/*}"/i386-pc "${grubcfg%/*}"/*-efi "${grubcfg%/*}"/grubenv 2>/dev/null)" ] && grubcfg=""
  grub_ok() {   # a menu whose entries for THIS Linux exist (entries for other systems on other disks are not ours to judge)
    local f
    [ -s "$grubcfg" ] && grep -q -E 'menuentry|blscfg' "$grubcfg" || return 1
    for f in $({ if grep -q '^### BEGIN /etc/grub.d/10_linux ' "$grubcfg"; then sed -n '\,^### BEGIN /etc/grub.d/10_linux ,,\,^### END /etc/grub.d/10_linux ,p' "$grubcfg"; else cat "$grubcfg"; fi; } | grep -o -E '/vmlinuz-[^ ]+' | sort -u); do
      [ -e "$T/boot/${f##*/}" ] || return 1; done
  }
  grub_bad=""; [ -n "$grubcfg" ] && ! grub_ok && grub_bad=yes
  if [ -z "$need_initrd$grub_bad" ]; then
    if [ -e "$T/etc/rpi-issue" ] || [ -d "$T/boot/firmware" ]; then say "  Start-up files look fine in Linux itself; a Raspberry Pi's own ones (its small first partition) aren't judged here."
    else say "  Start-up files look fine."; fi
  elif [ $rw = ro ] || [ $works = no ]; then
    [ -n "$need_initrd" ] && say "  Start-up file (initramfs) missing or damaged for:$need_initrd"
    [ -n "$grub_bad" ] && say "  The start menu (GRUB) is missing or points at files that aren't there."
    done_ "Linux \"$H\": start-up files broken (not repaired$([ $rw = ro ] && echo ': look only'))"
  else
    B="$RDIR/offline-repair-$STAMP-backup"; mkdir -p "$B"; [ -f "$grubcfg" ] && cp "$grubcfg" "$B/" 2>/dev/null
    if [ -n "$need_initrd" ]; then
      say "  Rebuilding the start-up file (initramfs) for:$need_initrd ..."
      for kv in $need_initrd; do
        if   [ -x "$T/usr/sbin/update-initramfs" ]; then
          if [ -e "$T/boot/initrd.img-$kv" ]; then in_target update-initramfs -u -k "$kv"; else in_target update-initramfs -c -k "$kv"; fi
        elif [ -x "$T/usr/bin/dracut" ] || [ -x "$T/usr/sbin/dracut" ]; then in_target dracut -f --kver "$kv"
        elif [ -x "$T/usr/bin/mkinitcpio" ]; then in_target mkinitcpio -P
        else false; fi </dev/null >>"$LOG" 2>&1
        f=""; for c in "$T/boot/initrd.img-$kv" "$T/boot/initramfs-$kv.img" "$T/boot/initrd-$kv" "$T/boot/initramfs-$kv" "$T/boot/initramfs-linux.img"; do [ -e "$c" ] && f=$c && break; done
        if [ -n "$f" ] && initramfs_ok "$f"; then say "  initramfs for $kv rebuilt"; done_ "Linux \"$H\": rebuilt the start-up file for $kv"
        else say "  initramfs for $kv could not be rebuilt"; done_ "Linux \"$H\": start-up file for $kv still broken"; boot_problem=yes; fi
      done
      grub_bad=yes   # the menu should list what is there now
    fi
    if [ -n "$grub_bad" ] && [ -n "$grubcfg" ]; then
      say "  Rebuilding the start menu (GRUB)..."
      if   [ -x "$T/usr/sbin/update-grub" ]; then in_target update-grub
      elif [ -x "$T/usr/sbin/grub2-mkconfig" ]; then in_target grub2-mkconfig -o "${grubcfg#$T}"
      elif [ -x "$T/usr/bin/grub-mkconfig" ] || [ -x "$T/usr/sbin/grub-mkconfig" ]; then in_target grub-mkconfig -o "${grubcfg#$T}"
      else false; fi </dev/null >>"$LOG" 2>&1; grc=$?
      if [ $grc = 0 ] && grub_ok; then say "  start menu rebuilt (old copy saved on the stick)"; done_ "Linux \"$H\": rebuilt the GRUB start menu"
      else say "  the start menu could not be rebuilt"; done_ "Linux \"$H\": GRUB menu still broken"; boot_problem=yes; fi
    fi
  fi
  sync
  for f in $(findmnt -rn -o TARGET | grep -E "^$T(/|\$)" | sort -r); do umount "$f" || umount -l "$f"; done
}
for item in $LINUX; do
  IFS='|' read -r dev t sv <<EOF
$item
EOF
  wants linux || { say "$dev: Linux found; skipped (you chose ${UNBRICK_OS} Recover)"; continue; }
  echo; repair_linux "$dev" "$t" "$sv"
done

# ---------- 5. Windows ----------
step "Step 5 of 5: Repairing Windows"
[ -z "$WINDOWS" ] && say "(no Windows on this computer)"
CLAMSCAN=""; CLAMDB=()
setup_clam() {
  local pc="$STICK/Tools/Linux/clamav-$(uname -m)"
  if [ -x "$pc/bin/clamscan" ]; then CLAMSCAN="$pc/bin/clamscan"; export LD_LIBRARY_PATH="$pc/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" CVD_CERTS_DIR="$pc/etc/certs"
  elif command -v clamscan >/dev/null; then CLAMSCAN=$(command -v clamscan); fi
  [ -d "$STICK/Tools/clamav-db" ] && [ -n "$(ls "$STICK/Tools/clamav-db" 2>/dev/null)" ] && CLAMDB=("--database=$STICK/Tools/clamav-db")
}
lower() { printf '%s' "$1" | tr 'A-Z' 'a-z'; }
quarantine_win() {   # $1 file, $2 virus name, $3 Windows root, $4 rw|ro. Lock a copy away; remove the original only when safe.
  local f=$1 sig=$2 rel hash z i back
  rel=${f#$3/}
  hash=$(sha256sum "$f" | cut -c1-64)
  say "  FOUND: $sig in $rel"
  # one bad message must not cost someone their whole mailbox, or one bad file a whole virtual computer
  case "$(lower "$rel")" in *.pst|*.ost|*.mbox|*.mbx|*/thunderbird/profiles/*|*.vdi|*.vmdk|*.vhd|*.vhdx|*.qcow2|*.ova|*.iso|*.img)
    say "    this is a mailbox or a disk image with other things in it, so it was left in place (delete the bad message or file inside it yourself)"
    WIN_LEFT=$((WIN_LEFT+1)); return;; esac
  quiet "    size $(wc -c < "$f" | tr -d ' ') bytes, SHA256 $hash, look it up: https://www.virustotal.com/gui/file/$hash"
  [ "$MODE" = scan ] && { say "    (check only: left in place)"; return; }
  case $sig in Heuristics.*|PUA.*) say "    left in place: this is only a guess by the scanner. Scan again with Microsoft Defender in Windows"; WIN_LEFT=$((WIN_LEFT+1)); return;; esac
  mkdir -p "$QDIR"; z="$QDIR/${hash:0:16}.zip"; i=2; while [ -e "$z" ]; do z="$QDIR/${hash:0:16}-$i.zip"; i=$((i+1)); done
  if [ ${#hash} != 64 ] || ! zip -q -j -P infected "$z" "$f" 2>>"$LOG" </dev/null; then rm -f "$z"; WIN_LEFT=$((WIN_LEFT+1)); say "    could not be locked away, so it was left in place"; return; fi
  # read the copy back and compare it before anything is removed (as quarantine.sh does)
  back=$(if command -v unzip >/dev/null; then unzip -p -P infected "$z" 2>>"$LOG" </dev/null
    else python3 -c 'import sys,zipfile,shutil; z=zipfile.ZipFile(sys.argv[1]); shutil.copyfileobj(z.open(z.namelist()[0],pwd=b"infected"),sys.stdout.buffer)' "$z" 2>>"$LOG"; fi | sha256sum | cut -c1-64)
  if [ "$back" != "$hash" ]; then rm -f "$z"; WIN_LEFT=$((WIN_LEFT+1)); say "    the locked copy could not be checked, so the original was left in place"; return; fi
  quiet "    locked in quarantine: Quarantine/offline-$STAMP/${z##*/} (password: infected)"
  if [ "$4" = ro ]; then say "    a locked copy is in Quarantine; the original was left (Windows was only opened to look)"; WIN_LEFT=$((WIN_LEFT+1)); return; fi
  case "$(lower "$rel")" in
    windows/temp/*) ;;
    windows/*|"program files"*)
      say "    a locked copy is in Quarantine; the original was left, because it sits among Windows' own files"
      say "    (removing it from outside could stop Windows starting: scan again with Microsoft Defender in Windows)"
      WIN_LEFT=$((WIN_LEFT+1)); return;;
  esac
  if rm -f "$f" && [ ! -e "$f" ]; then say "    removed (a locked copy is in Quarantine)"; WIN_REMOVED=$((WIN_REMOVED+1))
  else say "    WARNING the original could not be removed (a locked copy is in Quarantine)"; WIN_LEFT=$((WIN_LEFT+1)); fi
}
repair_windows() {   # $1 dev
  local dev=$1 W rw=rw found=0 line f sig d rc tmp errs
  local -a targets
  n=$((n+1)); W="$WORK/win$n"; mkdir -p "$W"
  WIN_REMOVED=0; WIN_LEFT=0
  case "$HIBERNATED$NTFS_RO" in *" $dev "*) rw=ro;; esac
  { [ "$MODE" = scan ] || disk_failing "$dev"; } && rw=ro
  if ! ntfs-3g -o "$rw" "$dev" "$W"; then
    rw=ro; ntfs-3g -o ro "$dev" "$W" || { say "Windows on $dev could not be opened. Repair it in Hiren's (chkdsk X: /f)."; done_ "Windows on $dev: could not be opened"; return; }
  fi
  # ntfs-3g quietly falls back to read-only (for example on a hibernated Windows): go by what it really did
  case ",$(findmnt -n -o OPTIONS --target "$W" | head -1)," in *,ro,*) rw=ro;; esac
  say "Windows on $dev opened$([ $rw = ro ] && echo ' (look only)')"
  [ -f "$W/Windows/WinSxS/pending.xml" ] && { say "  Windows was in the middle of installing an update."; done_ "Windows on $dev: an update is half installed (if Windows won't start, the report says how to take it back)"
    cat >> "$REPORT" <<'EOF'
    To take a half-installed update back (only Windows' own tools can do that safely):
      1. Switch the computer on and hold the power button as the Windows logo appears. Do this 3 times to get the recovery screen.
      2. Choose Troubleshoot > Advanced options > Uninstall Updates > Uninstall latest quality update.
      3. If that fails, choose Command Prompt there and type:   dism /image:C:\ /cleanup-image /revertpendingactions
EOF
  }

  # viruses
  setup_clam
  if [ -z "$CLAMSCAN" ]; then say "  No virus scanner on this stick for $(uname -m): virus check skipped."
  elif [ ${#CLAMDB[@]} = 0 ] && [ "${CLAMSCAN#$STICK}" != "$CLAMSCAN" ]; then say "  No virus definitions on the stick (run Prepare or build.sh with internet): virus check skipped."
  else
    targets=()
    if [ "${FULLSCAN:-0}" = 1 ]; then targets=("$W")
    else for d in Users ProgramData Windows/Temp Windows/System32/Tasks; do [ -d "$W/$d" ] && targets+=("$W/$d"); done; fi
    say "  Scanning for viruses (where they usually hide$( [ "${FULLSCAN:-0}" = 1 ] && echo ': whole disk' )). This can take a while..."
    tmp="$WORK/clam$n.txt"; errs="$WORK/clam$n.err"
    if [ ${#targets[@]} -gt 0 ]; then "$CLAMSCAN" "${CLAMDB[@]}" -r -i --no-summary "${targets[@]}" > "$tmp" 2> "$errs"; rc=$?; else : > "$tmp"; rc=0; fi
    cat "$errs" >> "$LOG"
    # The scanner prints file names as they are, so a name with a line break in it could pass off another file
    # (even one outside Windows) as the infected one. Keep only names inside this Windows disk that exist, then
    # scan exactly those again and act only on what that second scan confirms.
    : > "$tmp.cand"
    while IFS= read -r line; do
      case $line in *" FOUND") ;; *) continue;; esac
      f=${line%: *}
      case $f in "$W"/*) ;; *) continue;; esac
      [ -f "$f" ] && [ ! -L "$f" ] && printf '%s\n' "$f" >> "$tmp.cand"
    done < "$tmp"
    if [ -s "$tmp.cand" ]; then "$CLAMSCAN" "${CLAMDB[@]}" -i --no-summary --file-list="$tmp.cand" > "$tmp.2" 2>> "$LOG"; else : > "$tmp.2"; fi
    while IFS= read -r line; do
      case $line in *" FOUND") ;; *) continue;; esac
      f=${line%: *}; sig=${line##*: }; sig=${sig% FOUND}
      grep -q -x -F -e "$f" "$tmp.cand" || continue
      found=$((found+1))
      quarantine_win "$f" "$sig" "$W" "$rw"
    done < "$tmp.2"
    if [ $rc -ge 2 ] && [ $found = 0 ] && grep -q -i -E 'database|cvd|cld|Can.t initialize' "$errs"; then
      say "  The virus scanner could not start (its definitions are missing or damaged): virus check skipped."
      done_ "Windows on $dev: virus check could not run (update the definitions with Prepare or build.sh)"
    fi
    flagged=$(grep -c ' FOUND$' "$tmp"); [ "$flagged" -gt 0 ] || flagged=0
    if [ $rc -ge 2 ] && [ $found = 0 ] && grep -q -i -E 'database|cvd|cld|Can.t initialize' "$errs"; then :
    elif [ $found -lt $flagged ] || { [ $found = 0 ] && [ $rc = 1 ]; }; then
      say "  The scanner also flagged files whose names Unbrick can't handle safely; they were left in place."
      say "  Scan again with Microsoft Defender in Windows."
      done_ "Windows on $dev: $found virus(es) handled, others left in place (scan with Microsoft Defender in Windows)"
    elif [ $found = 0 ] && [ $rc -gt 1 ]; then
      say "  The virus scan did not finish or couldn't read some files. Nothing was found in what it could read."
      done_ "Windows on $dev: the virus check was not complete"
    elif [ $found = 0 ]; then say "  No viruses found."
    else done_ "Windows on $dev: $found virus(es) found, $WIN_REMOVED removed, $WIN_LEFT left in place (locked copies in Quarantine)"; fi
  fi
  sync; umount "$W" || umount -l "$W"
}
if wants windows; then for dev in $WINDOWS; do echo; repair_windows "$dev"; done
else [ -n "$WINDOWS" ] && say "Windows found; skipped (you chose ${UNBRICK_OS} Recover)"; WINDOWS=""; fi
if [ "$UNBRICK_OS" = macos ]; then
  echo; say "macOS Recover"
  if [ -z "$MACS" ]; then say "  No Mac disk was found on this computer."
  else
    say "  Mac disk(s): $MACS. Their health was checked above; Unbrick never writes to a Mac disk from here."
    say "  To repair macOS itself, restart and hold one of these straight after the start-up sound:"
    say "    Command-R: macOS Recovery (Disk Utility > First Aid, or reinstall macOS keeping your files)"
    say "    Option-Command-R: the same, downloaded from Apple, if the first doesn't start"
    say "    D: Apple Diagnostics (hardware test)"
    done_ "macOS: use Command-R (Recovery) for Disk Utility First Aid or a reinstall that keeps your files"
  fi
fi
if [ -n "$WINDOWS" ]; then
  echo
  if [ -n "$BCD_BAD" ] || [ -z "$BCD_OK" ]; then
    [ -n "$BCD_BAD" ] && say "Windows' start-up files (BCD) are damaged on:$BCD_BAD" || say "Windows' start-up files (BCD) were not found."
    done_ "Windows start-up files need rebuilding in Hiren's (see below)"
  else say "Windows' start-up files (BCD) are present."; fi
  for dev in $HIBERNATED; do case " $WINDOWS " in *" $dev "*)
    done_ "Windows on $dev was hibernated / Fast Startup: only checked. To allow repairs, start Windows and choose Restart, then boot the stick again";; esac; done
  cat >> "$REPORT" <<'EOF'

  If Windows still does not start: rebuild its start-up files in Hiren's BootCD PE.
  (Unbrick does not edit them from here: a mistake there stops Windows starting.)
    1. Restart, and in the Unbrick menu choose "Hiren's BootCD PE".
    2. Open File Explorer and note the letter of the disk that has the Windows folder (say C:).
    3. Open Command Prompt as administrator and type:   bcdboot C:\Windows /f ALL
    4. If it still won't start, type these and restart:  bootrec /scanos  then  bootrec /rebuildbcd
    Disk marked damaged? In the same window:  chkdsk C: /f
EOF
  echo "  How to rebuild them in Hiren's is written in the report."
fi

# ---------- summary, then restart ----------
step "Summary"
[ -z "$SUMMARY" ] && SUMMARY="
  - Nothing needed repairing"
[ "$RDIR" = /tmp/unbrick-reports ] && WHERE="only in memory, until the restart: $REPORT" || WHERE="on the stick: Reports/$(basename "$REPORT")"
printf '%s\n' "$SUMMARY" | sed '/^$/d' | tee -a "$REPORT"
next_step() {   # the one thing to do now, the most urgent first
  local again="run this again and choose to repair"
  case "$SUMMARY" in
    *"A disk is failing"*) echo "Copy your files off the failing disk before anything else. Then replace it."; return;;
    *"No internal disks found"*) echo "Check the disk's cable. If the disk still isn't found, it has probably failed."; return;; esac
  [ -z "${NOTOUCH# }" ] || { echo "Look at your files on$NOTOUCH""first. If they are worse than before, put the old state back:  bash \"$SELF\" undo"; return; }
  case "$SUMMARY" in
    *"repair incomplete"*|*"copy your files off"*) echo "Copy your files off the disk that couldn't be repaired before you try anything more.";;
    *"start-up file for "*" still broken"*|*"GRUB menu still broken"*|*"kernel missing"*|*"still damaged (needs internet)"*) echo "Linux may not start yet. Connect this computer to the internet and run this again.";;
    *"Linux was hibernated"*) echo "Start Linux, shut it down fully, then run this again.";;
    *"start-up files need rebuilding"*) echo "Rebuild Windows' start-up files. The steps are in the report.";;
    *"Nothing needed repairing"*) echo "Take the stick out and start the computer normally.";;
    *"file system errors"*|*"marked damaged"*|*"damaged packages:"*|*"start-up files broken"*) if [ "$MODE" = scan ]; then echo "Nothing was changed. To repair what was found, $again."; else echo "Take the stick out and start the computer. If it doesn't start, read the report."; fi;;
    *"Fast Startup"*|*"half installed"*|*chkdsk*) echo "Take the stick out and start the computer. If it doesn't start, the report says what to do.";;
    *BitLocker*) echo "Take the stick out and start the computer. If Windows doesn't start, you need its recovery key: aka.ms/myrecoverykey";;
    *) echo "Take the stick out and start the computer normally.";;
  esac
}
NEXT=$(next_step)
say "Report saved $WHERE"
say "What to do now: $NEXT"
sync

# next start: the computer's own disk, once, even with the stick still in (UEFI only; nothing permanent)
bootnext() {
  local out order id line pu d
  [ -d /sys/firmware/efi ] && command -v efibootmgr >/dev/null || return 1
  out=$(efibootmgr -v 2>/dev/null) || return 1
  order=$(printf '%s\n' "$out" | sed -n 's/^BootOrder: //p' | tr ',' ' ')
  for id in $order; do
    line=$(printf '%s\n' "$out" | grep -E "^Boot$id[* ]" | head -1)
    pu=$(printf '%s' "$line" | grep -o -i -E 'HD\([0-9]+,GPT,[0-9a-f-]{36}' | head -1 | cut -d, -f3 | tr 'A-Z' 'a-z')
    [ -n "$pu" ] || continue
    d=$(blkid -o device -t PARTUUID="$pu" | head -1)
    [ -n "$d" ] || continue
    is_stick "$d" && continue; is_usb "$d" && continue
    logrun efibootmgr -n "$id" && { quiet "next start: $(printf '%s' "$line" | sed 's/^Boot[0-9A-Fa-f]*[* ] *//; s/\t.*//; s/ *HD(.*//')"; return 0; }
  done
  return 1
}
if [ "${HANDSFREE:-0}" = 1 ]; then echo "$(date +%s) $(machine_tag)" > "$MARK"; sync; fi
# started by hand on a normal, running computer: never restart that (people have work open)
[ "${HANDSFREE:-0}" = 1 ] || [ -d /run/archiso ] || [ -d /run/live ] || NOREBOOT=1
[ -z "${NOTOUCH# }" ] || NOREBOOT=1      # starting the computer's own system would write to the disk that should be looked at first
if [ "${NOREBOOT:-0}" = 1 ]; then echo; echo "  Finished. The computer was not restarted."; exit 0; fi
cleanup
if [ "$MODE" = auto ] && [ -n "$LINUX$WINDOWS" ] && bootnext; then echo "  Next start: this computer's own disk, even if the stick is still in."
else echo "  Take the stick out so the computer starts from its own disk."; fi
for s in $(seq 30 -1 1); do
  printf '\r  Restarting in %2d s. Press any key to stay in SystemRescue. ' "$s"
  if wait_key; then
    echo; echo "  Staying in SystemRescue. Type  reboot  when you are done."
    [ -n "$LINUX$WINDOWS" ] && command -v efibootmgr >/dev/null && efibootmgr -N >>"$LOG" 2>&1
    exit 0
  fi
done
echo; echo "  Restarting..."; sync
systemctl reboot || reboot
