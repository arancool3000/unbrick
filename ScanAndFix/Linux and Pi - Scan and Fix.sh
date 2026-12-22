#!/bin/bash
# Scan and repair a Linux PC or Raspberry Pi:  sudo bash "Linux and Pi - Scan and Fix.sh"
#   MODE=ask (default) asks before every change, MODE=auto makes the safe fixes by itself, MODE=scan changes nothing.
# Also checks for a common SD card fault: files that silently hold the wrong contents.
# Every step is guarded: a failing command is logged to Reports/details/, and the person sees one plain line.

# ---- administrator rights. sudo itself may be what's broken, so there is a fallback and a plain message ----
if [ "$(id -u)" != 0 ]; then
  # a scan never opens a password window: it only asks when someone started it in a terminal
  askpw=""; [ "${MODE:-ask}" = scan ] && ! [ -t 0 ] && askpw=-n
  if command -v sudo >/dev/null 2>&1 && sudo $askpw -v 2>/dev/null; then exec sudo MODE="${MODE:-ask}" bash "$0" "$@" 2>/dev/null; fi
  if [ "${MODE:-ask}" != scan ] && command -v pkexec >/dev/null 2>&1 && [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
    pkexec env MODE="${MODE:-ask}" bash "$0" "$@" 2>/dev/null; rc=$?
    [ $rc -ne 126 ] && [ $rc -ne 127 ] && exit $rc
  fi
  echo "This repair needs administrator rights, and they could not be obtained (sudo may be broken on this computer)."
  echo "Next: log in as root and run it again, or start the computer from the Unbrick stick and pick the rescue system (SystemRescue) in its boot menu."
  exit 1
fi

MODE="${MODE:-ask}"
case "$MODE" in auto|scan|ask) ;; *) echo "Unknown MODE '$MODE': asking before every change instead."; MODE=ask;; esac
export MODE LC_ALL=C DEBIAN_FRONTEND=noninteractive
umask 022
STICK="$(cd "$(dirname "$0")/.." 2>/dev/null && pwd)"
[ -n "$STICK" ] && [ -d "$STICK/ScanAndFix" ] || { echo "Could not find the Unbrick stick's folders. Run this from the stick's ScanAndFix folder."; exit 1; }
cd / 2>/dev/null
STAMP=$(date +%F_%H%M 2>/dev/null || echo now)
HOST=$(hostname 2>/dev/null || cat /proc/sys/kernel/hostname 2>/dev/null); HOST=${HOST:-computer}

# ---- where the report goes: the stick, or this computer if the stick is full or read-only ----
REPDIR="$STICK/Reports"
if ! { mkdir -p "$REPDIR/details" && : >>"$REPDIR/.write-test" && rm -f "$REPDIR/.write-test"; } 2>/dev/null; then
  REPDIR=/var/tmp/unbrick-reports; mkdir -p "$REPDIR/details" 2>/dev/null
  echo "The stick can't be written to (full or read-only): the report goes to $REPDIR on this computer instead."
fi
REPORT="$REPDIR/$HOST-$STAMP.txt"; ERRLOG="$REPDIR/details/$HOST-$STAMP.log"
QDIR="$STICK/Quarantine/$HOST-$STAMP"
BK="$STICK/Backups/$HOST-$STAMP"            # copies of every system file this run changes (also kept on the computer)
LBK="/var/backups/unbrick/$STAMP"
# Raw error messages go to the details log, never to the screen (questions are asked on the terminal itself).
if { : >>"$ERRLOG"; } 2>/dev/null; then exec 2>>"$ERRLOG"; else exec 2>/dev/null; fi

say_() { printf '%s\n' "$*"; printf '%s\n' "$*" >>"$REPORT" 2>/dev/null; }
# Run from the rescue system on a Linux that isn't running (chroot): its services, network and kernel log aren't there to check.
CHROOT=""; [ "$(id -u)" = 0 ] && [ -e /proc/1/root/. ] && [ "$(stat -Lc %d:%i /proc/1/root/. 2>/dev/null)" != "$(stat -Lc %d:%i /. 2>/dev/null)" ] && CHROOT=1
log_() { printf '%s\n' "$*" >&2; }
have() { command -v "$1" >/dev/null 2>&1; }
T() { local s=$1; shift; if have timeout; then timeout "$s" "$@"; else "$@"; fi; }   # never hang on one command
ask() {   # $1 question, $2 "safe" (MODE=auto may say yes) or "risky" (only a person may say yes)
  case "$MODE" in
    scan) say_ "$1 -> skipped (scan only)"; return 1;;
    auto) if [ "${2:-safe}" = safe ]; then say_ "$1 -> yes (automatic)"; return 0; fi
          say_ "$1 -> left for you to decide (run again in ask mode)"; return 1;;
  esac
  if ! { : </dev/tty; } 2>/dev/null; then say_ "$1 -> skipped (no one here to answer)"; return 1; fi
  local a=""; read -r -p "$1 [y/N] " a </dev/tty 2>/dev/tty || a=""
  case "$a" in [yY]*) printf '%s\n' "$1 -> yes" >>"$REPORT" 2>/dev/null; return 0;; esac
  printf '%s\n' "$1 -> no" >>"$REPORT" 2>/dev/null; return 1
}
STEP=0; TOTAL=13
step() { STEP=$((STEP+1)); say_ ""; say_ "[$STEP/$TOTAL] $1"; log_ "=== step $STEP: $1"; }
SAVED=""
# put new contents into a file that must keep its place and rights; a failed write (full disk) puts the old contents back
write_over() {   # $1 new contents, $2 file
  local old; [ -s "$1" ] || return 1
  old=$(mktemp 2>/dev/null) && cat "$2" >"$old" 2>/dev/null || { rm -f "$old"; return 1; }
  if cat "$1" >"$2" 2>/dev/null && cmp -s "$1" "$2"; then rm -f "$old"; return 0; fi
  cat "$old" >"$2" 2>/dev/null; rm -f "$old"; return 1
}
# keep a copy of a system file before changing it: on the stick and on the computer. No copy, no change.
backup_file() {
  local f=$1 ok=1 rel; rel=$(printf '%s' "$f" | sed 's#^/##; s#/#__#g')
  [ -e "$f" ] || [ -L "$f" ] || return 0
  case "$SAVED" in *"|$f|"*) return 0;; esac   # already saved in this run: that first copy is the original
  mkdir -p "$BK" 2>/dev/null && cp -a "$f" "$BK/$rel" 2>/dev/null && ok=0
  mkdir -p "$LBK" 2>/dev/null && cp -a "$f" "$LBK/$rel" 2>/dev/null && ok=0
  [ $ok = 0 ] && SAVED="$SAVED|$f|"
  [ $ok = 0 ] || say_ "  WARNING: could not save a copy of $f first, so it was left unchanged"
  return $ok
}
# hide secrets and home-folder names before a command line goes into the report
clean_() { sed -E 's#/home/[^/ ]+#/home/~#g; s#\b(pass(word)?|passwd|pwd|token|secret|api[_-]?key|apikey|auth)([=:]| +)[^ ]+#\1\3***#Ig; s#[A-Za-z0-9+_=-]{32,}#***#g' | cut -c1-160; }
net_ip_ok() {   # internet by address (ping is blocked on some networks, so also try a plain connection)
  T 4 ping -c1 -W3 1.1.1.1 >/dev/null 2>&1 && return 0
  T 5 bash -c 'exec 9<>/dev/tcp/1.1.1.1/443' 2>/dev/null && return 0
  T 5 bash -c 'exec 9<>/dev/tcp/9.9.9.9/443' 2>/dev/null
}
dns_ok() { T 8 getent ahosts deb.debian.org >/dev/null 2>&1 || T 8 getent ahosts one.one.one.one >/dev/null 2>&1; }
apt_busy() { have fuser && fuser /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock >/dev/null 2>&1; }
# install / reinstall packages: the stick's own copies first when offline, then the internet. Prints one plain line.
pkg_reinstall() {
  local pk="$*" PD="$STICK/Prepared/$HOST/debs" x f out
  [ -n "$pk" ] || return 1
  if ! have apt-get; then say_ "  can't reinstall here: this isn't a Debian-family system"; return 1; fi
  if apt_busy; then say_ "  WARNING: another program is installing updates right now. Try again in a few minutes."; return 1; fi
  out=$(T 900 apt-get install --reinstall -y -q --no-remove -o Dpkg::Options::=--force-confold $pk 2>&1); x=$?; log_ "$out"
  if [ $x -ne 0 ] || printf '%s' "$out" | grep -q -E '^(E:|Err:)'; then
    if [ -d "$PD" ]; then
      for x in $pk; do f=$(ls "$PD/${x}_"*.deb 2>/dev/null | tail -1); [ -n "$f" ] && T 300 dpkg -i "$f" >&2 2>&1 && say_ "  reinstalled $x offline from the stick"; done
    else
      printf '%s' "$out" | grep -q -i -E 'could not resolve|temporary failure|unable to fetch|failed to fetch' && say_ "  no internet, and this stick has no stored copies yet (run Prepare once while the computer is healthy)"
      return 1
    fi
  fi
  return 0
}
# a .deb archive for a package: stick copy, download cache, or the internet
deb_for() {
  local p=$1 f d
  for d in "$STICK/Prepared/$HOST/debs" /var/cache/apt/archives; do f=$(ls "$d/${p}_"*.deb 2>/dev/null | tail -1); [ -n "$f" ] && { echo "$f"; return 0; }; done
  have apt-get || return 1
  d="$TMPD/debs"; mkdir -p "$d" 2>/dev/null || return 1
  (cd "$d" && T 120 apt-get download -qq "$p" >&2 2>&1); f=$(ls "$d/${p}_"*.deb 2>/dev/null | head -1)
  [ -n "$f" ] && echo "$f"
}
TMPD=$(mktemp -d 2>/dev/null || echo /tmp/unbrick-$$); mkdir -p "$TMPD" 2>/dev/null; chmod 755 "$TMPD" 2>/dev/null
trap 'rm -rf "$TMPD" 2>/dev/null' EXIT
trap 'say_ ""; say_ "Stopped before the end. The report so far is in $REPORT"; exit 130' INT TERM

say_ "=== Scan & Fix: $HOST, $(date) ==="
[ "$MODE" = scan ] && say_ "  (scan only: nothing will be changed)"

# =====================================================================================================
step "Tools this repair needs"
PY=""
py_ok() { have python3 && T 30 python3 -c 'import os, sys, json, hashlib, re, subprocess, glob, tarfile' >/dev/null 2>&1; }
if py_ok; then PY=python3; say_ "  python3 works"
else
  if have python3; then say_ "  WARNING: python3 is installed but broken. Unbrick's app and some checks need it."
  else say_ "  WARNING: python3 is missing. Unbrick's app and some checks need it."; fi
  if have dpkg-query && ask "  Reinstall python3?" safe; then
    pk=$(dpkg-query -W -f='${db:Status-Abbrev} ${binary:Package}\n' 2>/dev/null | awk '$1=="ii"{print $2}' | grep -E '^(lib)?python3(\.[0-9]+)?(-minimal|-stdlib)?(:[a-z0-9]+)?$' | tr '\n' ' ')
    pkg_reinstall ${pk:-python3 python3-minimal}
    py_ok && { PY=python3; say_ "  python3 restored and working again"; }
  fi
  [ -z "$PY" ] && say_ "  ALERT: python3 can't be used here. To repair it: restart the computer from the Unbrick stick and choose the rescue system (SystemRescue) in its boot menu; it has its own Python. This scan carries on without the checks that need it."
fi

# =====================================================================================================
step "Disks and free space"
T 30 lsblk -o NAME,SIZE,FSTYPE,MOUNTPOINT 2>/dev/null | sed 's/^/  /' | tee -a "$REPORT"
T 30 df -h -x tmpfs -x devtmpfs -x squashfs -x overlay 2>/dev/null | sed 's/^/  /' | tee -a "$REPORT"
if have smartctl; then for d in $(lsblk -dn -o NAME -e7 2>/dev/null); do say_ "  /dev/$d: $(T 30 smartctl -H "/dev/$d" 2>/dev/null | grep -i result || echo 'no SMART (normal for SD cards)')"; done; fi
# almost-full file systems (below 5% free space, or below 5% free file slots)
LOW=""
while read -r src typ size used avail pct mp; do
  case "$typ" in ext2|ext3|ext4|xfs|btrfs|f2fs|jfs|reiserfs|vfat) ;; tmpfs) case "$mp" in /tmp|/var/*|/run) ;; *) continue;; esac;; *) continue;; esac
  case "$mp" in "$STICK"|"$STICK"/*|/media/*|/mnt/*|/run/media/*) continue;; esac
  case "$size$avail" in *[!0-9]*|"") continue;; esac
  [ "$size" -gt 0 ] || continue
  freep=$((avail*100/size))
  if [ "$freep" -lt 5 ] && [ "$avail" -lt 10485760 ]; then LOW="$LOW $mp"; say_ "  WARNING: $mp is almost full: ${freep}% free ($((avail/1024)) MB). Programs and updates fail when a disk is full."; fi
done < <(T 30 df -P -T -k 2>/dev/null | tail -n +2)
while read -r src itot iused ifree ipct mp; do
  case "$itot$ifree" in *[!0-9]*|"") continue;; esac
  [ "$itot" -gt 1000 ] && [ $((ifree*100/itot)) -lt 5 ] && case "$mp" in /|/var|/home|/tmp|/usr) LOW="$LOW $mp"; say_ "  WARNING: $mp has run out of room for new files (too many small files), even if it has space left.";; esac
done < <(T 30 df -P -i -x tmpfs -x devtmpfs -x squashfs 2>/dev/null | tail -n +2)
mp_of() { df -P "$1" 2>/dev/null | awk 'NR==2{print $6}'; }
avail_k() { df -P -k "$1" 2>/dev/null | awk 'NR==2{print $4}'; }
if [ -z "$LOW" ]; then say_ "  every disk has enough free space"
else
  for mp in $(printf '%s\n' $LOW | sort -u); do
    before=$(avail_k "$mp"); cleaned=0
    onmp() { [ -e "$1" ] && [ "$(mp_of "$1")" = "$mp" ]; }
    if onmp /var/cache/apt/archives || onmp /var/log; then
      if ask "  Free space on $mp (downloaded update files and old system logs; nothing personal)?" safe; then
        if onmp /var/cache/apt/archives && have apt-get; then T 120 apt-get clean >&2 2>&1; cleaned=1; fi
        if onmp /var/log; then
          have journalctl && T 120 journalctl --vacuum-size=100M --vacuum-time=14d >&2 2>&1
          # rotated logs only (the old, already-closed copies); the logs in use stay
          T 120 find /var/log -xdev -type f \( -name '*.gz' -o -name '*.xz' -o -name '*.bz2' -o -name '*.zst' -o -name '*.[0-9]' -o -name '*.[0-9].log' -o -name '*.old' \) -delete 2>/dev/null
          cleaned=1
        fi
      fi
    fi
    if [ "$mp" = /boot ] && have apt-get && ask "  Remove old, unused kernels from /boot (the one running now is kept)?" risky; then
      T 900 apt-get autoremove --purge -y -q >&2 2>&1; cleaned=1; fi
    after=$(avail_k "$mp")
    if [ "$cleaned" = 1 ] && [ -n "$before" ] && [ -n "$after" ] && [ "$after" -gt "$before" ]; then
      say_ "  FIXED: freed $(( (after-before)/1024 )) MB on $mp (space restored)"; fi
    # a runaway log (one file grown huge) is the usual reason a Pi fills up
    if [ -d /var/log ] && [ "$(mp_of /var/log)" = "$mp" ]; then
      big=$(T 60 find /var/log -xdev -type f -size +500M 2>/dev/null | head -3)
      for f in $big; do
        say_ "  WARNING: the log $f is $(du -sh "$f" 2>/dev/null | cut -f1): something is writing errors non-stop"
        if ask "  Shrink $f to its last 50 MB?" risky; then
          tf=$(mktemp "$f.XXXX" 2>/dev/null) && tail -c 52428800 "$f" >"$tf" 2>/dev/null && cat "$tf" >"$f" 2>/dev/null && say_ "  FIXED: $f shrunk (space restored)"; rm -f "$tf"
        fi
      done
    fi
    say_ "  Biggest folders and files on $mp (move or delete what you don't need; Unbrick never deletes personal files):"
    T 120 du -x -a -m -d 2 "$mp" 2>/dev/null | sort -rn | awk -v m="$mp" '$2!=m' | head -8 | while read -r s p; do say_ "    $s MB  $(printf '%s' "$p" | clean_)"; done
    now=$(avail_k "$mp"); tot=$(df -P -k "$mp" 2>/dev/null | awk 'NR==2{print $2}')
    [ -n "$now" ] && [ -n "$tot" ] && [ "$tot" -gt 0 ] && [ $((now*100/tot)) -lt 5 ] && [ "$now" -lt 10485760 ] && say_ "  WARNING: $mp is still almost full. Move big files from the list above to another drive."
  done
fi

# =====================================================================================================
step "Power (Raspberry Pi and laptop battery)"
if have vcgencmd; then
  t=$(T 10 vcgencmd get_throttled 2>/dev/null); say_ "  ${t:-power state unknown}"
  case "$t" in throttled=0x0) false;; throttled=0x*) true;; *) false;; esac && say_ "  WARNING: under-voltage or overheating has happened. Check the power supply and cables."
  say_ "  temperature: $(T 10 vcgencmd measure_temp 2>/dev/null || echo unknown)"
else say_ "  not a Pi"; fi
for b in /sys/class/power_supply/BAT*; do
  [ -d "$b" ] || continue
  full=$(cat "$b/energy_full" 2>/dev/null || cat "$b/charge_full" 2>/dev/null); des=$(cat "$b/energy_full_design" 2>/dev/null || cat "$b/charge_full_design" 2>/dev/null)
  cyc=$(cat "$b/cycle_count" 2>/dev/null); h=""
  case "$full$des" in ''|*[!0-9]*) ;; *) [ "${des:-0}" -gt 0 ] && [ "${full:-0}" -gt 0 ] && h=$((full*100/des));; esac
  case "$cyc" in ''|*[!0-9]*) cyc="";; esac
  say_ "  battery $(basename "$b"): ${h:-?}% of its original capacity${cyc:+, $cyc charge cycles}"
  [ -n "$h" ] && [ "$h" -lt 80 ] && say_ "  WARNING: the battery is worn. This laptop may shut down suddenly away from the charger. Plan a battery replacement."
done

# =====================================================================================================
step "File system errors in the kernel log"
# (the kernel's routine "low memory corruption" check and empty DVD or floppy drives are not disk errors)
KRAW=""; [ -n "$CHROOT" ] || KRAW=$(T 20 dmesg 2>/dev/null)
KLOG=$(printf '%s\n' "$KRAW" | grep -v -i -E 'memory corruption|bios corruption|dev (sr|fd)[0-9]')
KERR=$(printf '%s\n' "$KLOG" | grep -i -E "ext[234]-fs error|i/o error|mmc.*(error|timeout)|corrupt")
[ -n "$KERR" ] && printf '%s\n' "$KERR" | tail -10 | sed 's/^/  /' | tee -a "$REPORT"
# repair every damaged file system that isn't in use (the running system's own disk is checked at next boot)
for d in $(printf '%s\n' "$KLOG" | grep -o -i -E "ext[234]-fs error \(device [a-z0-9]+\)" | grep -o -E "device [a-z0-9]+" | awk '{print $2}' | sort -u); do
  dev=/dev/$d; [ -b "$dev" ] || continue
  case "$d" in loop*|ram*|zram*) say_ "  $dev is a disk image, not a disk: it has errors but was left alone"; continue;; esac
  if findmnt -n -S "$dev" -o TARGET 2>/dev/null | grep -q -x /; then
    if [ "$MODE" = scan ]; then say_ "  WARNING: $dev is the running system's disk and has errors: it needs a full check at a restart (scan only: not scheduled)"
    elif touch /forcefsck 2>/dev/null; then say_ "  $dev is the running system: full check scheduled for the next restart"
    else say_ "  WARNING: $dev is the running system's disk and has errors, but a check could not be scheduled. Start the computer from the Unbrick stick to check it."; fi
    continue; fi
  pd=$(lsblk -no PKNAME "$dev" 2>/dev/null | head -1)
  if printf '%s\n' "$KLOG" | grep -q -i -E "i/o error.*dev (${pd:-$d}|$d)\b" || T 30 smartctl -H "$dev" 2>/dev/null | grep -q -i -E 'result: *FAILED|FAILING_NOW'; then
    say_ "  WARNING: $dev may be failing (it can't read or write some places), so it was not repaired: repairing can finish it off. Copy your files off first."; continue; fi
  if ask "  Repair the file system on $dev?" safe; then
    mp=$(findmnt -n -S "$dev" -o TARGET 2>/dev/null | head -1)
    if [ -n "$mp" ] && ! umount "$dev" 2>/dev/null; then say_ "  $dev is in use, so it can't be checked now. Close what's using it (or restart) and run this again."; continue; fi
    tf=$(mktemp 2>/dev/null || echo /dev/null)
    T 3600 e2fsck -f -y "$dev" >"$tf" 2>&1; rc=$?; cat "$tf" >&2
    if [ $rc -le 2 ]; then say_ "  $dev repaired"; else say_ "  $dev: repair incomplete (code $rc). Copy it with ddrescue before trying more."; fi
    [ "$tf" != /dev/null ] && rm -f "$tf"
    # by folder first: that way it gets the options set in /etc/fstab
    [ -n "$mp" ] && { { mount "$mp" 2>/dev/null || mount "$dev" "$mp" 2>/dev/null; } && say_ "  remounted at $mp" || say_ "  WARNING: $dev could not be opened again at $mp. Restart the computer."; }
  fi
done
if [ -n "$CHROOT" ]; then say_ "  not checked: this system isn't running right now"
elif [ -z "$KRAW" ]; then say_ "  the kernel log could not be read, so disk errors were not checked"
elif [ -z "$KERR" ]; then say_ "  no disk errors logged since the last restart"; fi

# =====================================================================================================
step "Disks the computer mounts at startup (/etc/fstab)"
# An entry for a disk that's gone (unplugged, reformatted) stops some computers starting, dropping them to an
# "emergency mode" screen. Entries for anything but the main system disk can be turned off safely.
if [ ! -r /etc/fstab ]; then say_ "  no /etc/fstab: nothing to check"
else
  BADL=""; ROOTBAD=""; n_ok=0
  dev_exists() {   # does the device an fstab entry names exist right now?
    local s v; s=$(printf '%b' "${1//\\0/\\00}")   # fstab writes a space in a name as \040
    case "$s" in
      UUID=*)      v=${s#UUID=};      v=${v//\"/}; blkid -U "$v" >/dev/null 2>&1 || [ -e "/dev/disk/by-uuid/$v" ];;
      LABEL=*)     v=${s#LABEL=};     v=${v//\"/}; blkid -L "$v" >/dev/null 2>&1 || [ -e "/dev/disk/by-label/$v" ];;
      PARTUUID=*)  v=${s#PARTUUID=};  v=${v//\"/}; [ -e "/dev/disk/by-partuuid/$v" ] || [ -e "/dev/disk/by-partuuid/$(printf '%s' "$v" | tr 'A-Z' 'a-z')" ];;
      PARTLABEL=*) v=${s#PARTLABEL=}; v=${v//\"/}; [ -e "/dev/disk/by-partlabel/$v" ];;
      /*)          [ -e "$s" ];;
      *)           return 2;;
    esac
  }
  while IFS='|' read -r ln spec mp typ opts nf; do
    if [ "$nf" -lt 3 ]; then
      say_ "  WARNING: line $ln of /etc/fstab is incomplete (should list a disk, a folder and a type)"
      case "$mp" in /|/usr) ROOTBAD=1;; *) BADL="$BADL $ln";; esac; continue; fi
    case "$typ" in proc|sysfs|tmpfs|devpts|devtmpfs|securityfs|cgroup|cgroup2|debugfs|tracefs|efivarfs|hugetlbfs|mqueue|pstore|configfs|fusectl|binfmt_misc|autofs|ramfs|virtiofs|9p|overlay|fuse*|zfs) continue;; esac
    case "$typ:$spec" in nfs*|cifs*|smb*|*sshfs*|glusterfs*|ceph*|davfs*|*:*:*|*://*) say_ "  $mp: network share (checked when the network is up)"; continue;; esac
    case "$spec" in none|"") continue;; esac
    dev_exists "$spec"; rc=$?
    [ $rc = 2 ] && continue
    if [ $rc = 0 ]; then n_ok=$((n_ok+1)); continue; fi
    where=$mp; [ "$typ" = swap ] && where="swap space"
    case "$spec" in /dev/disk/*) ;; /dev/mapper/*|/dev/md*|/dev/dm-*|/dev/*/*)
      say_ "  $where: its disk ($spec) isn't available right now; it may need unlocking or assembling first, so it was left as it is"; continue;; esac
    case ",$opts," in
      *,noauto,*|*,x-systemd.automount,*) say_ "  $where: its disk ($spec) isn't here, but it isn't mounted at startup anyway"; continue;;
      *,nofail,*) say_ "  $where: its disk ($spec) isn't here; marked 'nofail', so startup carries on without it"; continue;;
    esac
    case "$mp" in
      /|/usr) ROOTBAD=1; say_ "  ALERT: the entry for the main system disk ($mp) names a disk that isn't here ($spec). The computer may not start.";;
      *) BADL="$BADL $ln"; say_ "  WARNING: $where is set to mount a disk that isn't connected ($spec). This can stop the computer starting.";;
    esac
  done < <(awk '{ sub(/\r$/,""); if ($0 ~ /^[ \t]*(#|$)/) next; print NR "|" $1 "|" $2 "|" $3 "|" $4 "|" NF }' /etc/fstab 2>/dev/null)
  if [ -n "$ROOTBAD" ]; then
    r=$(findmnt -n -o UUID / 2>/dev/null)
    rr=""; [ -n "$r" ] && rr=" The running system's disk is UUID=$r."
    say_ "  The main disk can't be changed safely from here.$rr If the computer won't start, boot the Unbrick stick's rescue system and correct that line in /etc/fstab."
  fi
  # an encrypted disk that is still locked hides the disks inside it: then only a person decides
  FSAFE=safe
  while read -r cname rest; do case "$cname" in ''|\#*) continue;; esac; [ -e "/dev/mapper/$cname" ] || FSAFE=risky; done < <(cat /etc/crypttab 2>/dev/null)
  [ "$FSAFE" = risky ] && [ -n "$BADL" ] && say_ "  (an encrypted disk listed in /etc/crypttab isn't unlocked, so a missing disk may just be inside it)"
  if [ -n "$BADL" ]; then
    if ask "  Turn off the entries for disks that aren't connected, so startup can't get stuck on them (a copy of the file is kept)?" $FSAFE; then
      if backup_file /etc/fstab; then
        tf=$(mktemp /etc/.fstab.XXXXXX 2>/dev/null) && \
        awk -v bad="$BADL " -v st="$STAMP" 'BEGIN{n=split(bad,a," "); for(i=1;i<=n;i++) b[a[i]]=1} (NR in b){print "#unbrick-off " st ": " $0; next} {print}' /etc/fstab >"$tf" 2>/dev/null && \
        [ -s "$tf" ] && chmod 644 "$tf" && mv -f "$tf" /etc/fstab && {
          have systemctl && T 60 systemctl daemon-reload >&2 2>&1
          say_ "  FIXED: startup disk list repaired: $(printf '%s\n' $BADL | wc -l | tr -d ' ') entries turned off (marked '#unbrick-off'; copy in $BK)"
        } || { rm -f "$tf" 2>/dev/null; say_ "  WARNING: could not change /etc/fstab (read-only system?)"; }
      fi
    fi
  fi
  [ -z "$BADL$ROOTBAD" ] && say_ "  all $n_ok startup disks are present"
  if have findmnt && ! T 30 findmnt --verify --tab-file /etc/fstab >/dev/null 2>&1; then
    T 30 findmnt --verify --tab-file /etc/fstab 2>&1 | grep -E '^\s*\[E\]' | grep -v -i -E 'unreachable|not found|virtiofs|unknown filesystem type .(virtiofs|9p)' | head -3 | sed 's/^ *\[E\] */  note: /' | tee -a "$REPORT"
  fi
fi

# =====================================================================================================
step "Installed files that no longer match their package (wrong contents)"
CHK() {
  local o r   # CHKFAIL = the check broke off, so silence must not read as "all fine"
  if have debsums; then o=$(T 1800 debsums -s 2>&1); r=$?; printf '%s\n' "$o" | grep '^debsums: '; [ $r -ge 124 ] && echo CHKFAIL
  elif [ -n "$PY" ]; then o=$(T 1800 python3 "$STICK/ScanAndFix/checkfiles.py" 2>/dev/null); r=$?; printf '%s\n' "$o" | grep '^debsums: '; [ $r != 0 ] && echo CHKFAIL
  elif have dpkg; then   # no python: dpkg's own check, in the same words
    T 1800 dpkg --verify 2>/dev/null | awk '$1 ~ /^\?\?5/ || $1=="missing" {print $NF}' | while read -r f; do
      p=$(dpkg -S "$f" 2>/dev/null | head -1 | cut -d: -f1); [ -e "$f" ] && w=changed || w=missing
      echo "debsums: $w file $f (from ${p:-unknown} package)"; done
  fi
}
# Small systems (Ubuntu Minimal, Armbian, containers) leave out manuals and translations on purpose: not damage.
CHKF() { CHK | grep -v -E '^debsums: missing file /usr/share/(doc|man|locale|info|help|lintian|gnome/help|omf|doc-base|bug)/'; }
if ! have dpkg; then say_ "  not a Debian-family system: skipped"
else
  say_ "  checking every installed file against its package's fingerprint (takes a minute)"
  BADF=$(CHKF); CF=""; case "$BADF" in *CHKFAIL*) CF=1; BADF=$(printf '%s\n' "$BADF" | grep -v '^CHKFAIL$');; esac
  [ -n "$CF" ] && say_ "  WARNING: this check stopped before the end, so some files were NOT checked"
  if [ -z "$BADF" ]; then [ -n "$CF" ] || say_ "  all system files match their packages"
  else
    nb=$(printf '%s\n' "$BADF" | grep -c .)
    printf '%s\n' "$BADF" | head -10 | sed 's/^/  /' | tee -a "$REPORT"
    [ "$nb" -gt 10 ] && { say_ "  and $((nb-10)) more (all of them are in the details log)"; log_ "$BADF"; }
    if ask "  Reinstall the packages that own those files?" safe; then
      pk=$(printf '%s\n' "$BADF" | grep -o -E '\(from [^ ]+ package\)' | awk '{print $2}' | grep -v '^unknown$' | sort -u)
      say_ "  reinstalling: $(echo $pk | cut -d' ' -f1-10)$([ "$(echo $pk | wc -w)" -gt 10 ] && echo " and $(( $(echo $pk | wc -w) - 10 )) more")"
      # someone may have changed one of these files on purpose: keep their version
      while IFS= read -r f; do [ -f "$f" ] && backup_file "$f"; done < <(printf '%s\n' "$BADF" | sed -n 's/^debsums: changed file \(.*\) (from .* package)$/\1/p')
      pkg_reinstall $pk
      left=$(CHKF | grep -c .); [ "$left" -eq 0 ] && say_ "  all system files match their packages again" || say_ "  $left files still differ (offline? apt needs the internet or a package cache)"
    fi
  fi
fi

# =====================================================================================================
step "Permissions on system files and folders"
if ! have dpkg; then say_ "  not a Debian-family system: skipped"
elif [ -n "$PY" ]; then
  PERMS=$(T 900 python3 "$STICK/ScanAndFix/checkfiles.py" --perms --stick "$STICK" 2>/dev/null)
  if [ -z "$(printf '%s\n' "$PERMS" | grep -v 'left as it is$')" ] && [ "$(printf '%s\n' "$PERMS" | grep -c 'left as it is$')" -le 20 ]; then
    say_ "  system permissions are as their packages set them"
  else
    printf '%s\n' "$PERMS" | grep -v 'left as it is$' | sed 's/^perms: /  /' | tee -a "$REPORT"
    nu=$(printf '%s\n' "$PERMS" | grep -c 'left as it is$')
    [ "$nu" -gt 20 ] && say_ "  WARNING: $nu system folders can't be opened by normal users. That's unusual; a wrong 'chmod' may have hit them (details in the report)."
    printf '%s\n' "$PERMS" | grep 'left as it is$' >>"$REPORT" 2>/dev/null
    if printf '%s\n' "$PERMS" | grep -v -q -e 'left as it is$' -e 'needs administrator' -e '^perms: \.\.\.'; then
      if ask "  Put the correct permissions back (the old ones are saved so this can be undone)?" safe; then
        mkdir -p "$BK" 2>/dev/null || BK=$LBK; mkdir -p "$BK" 2>/dev/null
        dl=""; net_ip_ok && dl=--download
        T 1800 python3 "$STICK/ScanAndFix/checkfiles.py" --perms --fix $dl --stick "$STICK" --backup "$BK/permissions-before.sh" 2>/dev/null | grep -v '^perms: ' | sed 's/^/  /' | tee -a "$REPORT"
      fi
    fi
  fi
else   # no python: the handful of settings that decide whether the computer works at all
  bad=0
  for e in "/ 755" "/etc 755" "/usr 755" "/usr/bin 755" "/tmp 1777" "/var/tmp 1777" "/etc/passwd 644" "/etc/group 644" "/etc/sudoers 440" "/usr/bin/sudo 4755"; do
    set -- $e; [ -e "$1" ] || continue
    cur=$(stat -c '%a' "$1" 2>/dev/null); own=$(stat -c '%u' "$1" 2>/dev/null)
    if [ "$cur" != "$2" ] || [ "$own" != 0 ]; then bad=1; say_ "  $1 is $cur (owner $own), should be $2 (owner root)"
      if ask "  Put $1 back to $2?" safe; then
        mkdir -p "$BK" 2>/dev/null && echo "chown $own '$1'; chmod $cur '$1'" >>"$BK/permissions-before.sh"
        chown 0 "$1" 2>/dev/null; chmod "$2" "$1" 2>/dev/null && say_ "  FIXED: $1 restored to $2"; fi
    fi
  done
  [ $bad = 0 ] && say_ "  the key system permissions are correct (full check needs python3)"
fi

# =====================================================================================================
step "Admin rights (sudo settings)"
if ! have visudo; then say_ "  sudo isn't installed: nothing to check"
else
  VC=$(T 30 visudo -c 2>&1); vrc=$?; log_ "$VC"
  if [ $vrc = 0 ]; then say_ "  sudo settings are valid"
  else
    # add-on files first: the main file's check reads them too, so a broken add-on would hide a good main file
    files=$(printf '%s\n' "$VC" | grep -v 'parsed OK' | grep -o -E '/etc/sudoers(\.d/[^: ]+)?' | sort -u | sort -r)
    [ -z "$files" ] && files=/etc/sudoers
    for f in $files; do
      [ -e "$f" ] || continue
      lnum=$(printf '%s\n' "$VC" | grep -F -e "$f:" -e "$f " | grep -o -E "(:| line )[0-9]+" | head -1 | grep -o -E '[0-9]+')
      if printf '%s\n' "$VC" | grep -F -e "$f:" -e "$f " | grep -q -i -E 'permission|owned by|mode'; then
        say_ "  WARNING: $f has unsafe permissions, so sudo refuses to use it (admin rights are broken)"
        if ask "  Put the correct permissions back on $f?" safe; then
          backup_file "$f" && chown root:root "$f" 2>/dev/null && chmod 0440 "$f" 2>/dev/null && say_ "  FIXED: permissions on $f restored"; fi
        T 30 visudo -c -f "$f" >/dev/null 2>&1 && continue
      fi
      say_ "  WARNING: $f has a mistake${lnum:+ on line $lnum}, so sudo (admin rights) doesn't work"
      if [ "$f" = /etc/sudoers ]; then
        # a known-good copy: the one the stick stored while healthy, a package manager copy, or the package original
        good=""; tf=$(mktemp 2>/dev/null)
        for c in "$STICK/Prepared/$HOST/sudoers" /etc/sudoers.dpkg-old /etc/sudoers.dpkg-dist /etc/sudoers.ucf-dist /etc/sudoers.bak /etc/sudoers~; do
          [ -s "$c" ] && T 30 visudo -c -q -f "$c" >/dev/null 2>&1 && { good=$c; break; }
        done
        if [ -z "$good" ] && [ -n "$tf" ]; then
          deb=$(deb_for sudo)
          [ -n "$deb" ] && dpkg-deb --fsys-tarfile "$deb" 2>/dev/null | tar -xO ./etc/sudoers >"$tf" 2>/dev/null && [ -s "$tf" ] && T 30 visudo -c -q -f "$tf" >/dev/null 2>&1 && good=$tf
        fi
        if [ -z "$good" ]; then say_ "  no good copy of the sudo settings was found (no internet, nothing stored on the stick)"
        elif ask "  Restore the sudo settings from a known-good copy (the broken file is kept)?" safe; then
          backup_file /etc/sudoers && install -m 0440 -o root -g root "$good" /etc/sudoers.unbrick-new 2>/dev/null && mv -f /etc/sudoers.unbrick-new /etc/sudoers 2>/dev/null \
            && say_ "  FIXED: sudo settings restored from $( [ "$good" = "$tf" ] && echo "the sudo package" || echo "$good" )"
        fi
        [ -n "$tf" ] && rm -f "$tf"
      else
        # an add-on file: sudo skips names containing a dot, so renaming turns it off without deleting it
        good="$STICK/Prepared/$HOST/sudoers.d/$(basename "$f")"
        if [ -s "$good" ] && T 30 visudo -c -q -f "$good" >/dev/null 2>&1; then
          ask "  Restore $f from the copy the stick stored while the computer was healthy?" safe && backup_file "$f" \
            && install -m 0440 -o root -g root "$good" "$f" 2>/dev/null && say_ "  FIXED: $f restored from the stick's copy"
        elif ask "  Turn off the broken add-on file $f (renamed to $(basename "$f").unbrick-off, not deleted)?" safe; then
          backup_file "$f" && mv -f "$f" "$f.unbrick-off" 2>/dev/null && say_ "  FIXED: switched $f off (sudo settings repaired; rename it back to undo)"
        fi
      fi
    done
    if T 30 visudo -c >/dev/null 2>&1; then say_ "  sudo settings are valid again"
    elif [ "$MODE" != scan ]; then say_ "  ALERT: sudo is still broken. Log in as root, or boot the Unbrick stick's rescue system, and fix /etc/sudoers with 'visudo'."; fi
  fi
fi

# =====================================================================================================
step "Failed services"
FAILED=""; SVC_OK=""
if have systemctl && [ -z "$CHROOT" ]; then SLIST=$(T 30 systemctl --failed --no-legend --plain 2>/dev/null) && SVC_OK=1; FAILED=$(printf '%s\n' "$SLIST" | awk '{print $1}' | grep -E '\.(service|mount|socket|timer)$'); fi
if [ -z "$SVC_OK" ]; then say_ "  not checked: the service manager (systemd) isn't running here"
elif [ -z "$FAILED" ]; then say_ "  no failed services"
else
  nb=$(printf '%s\n' "$FAILED" | grep -c .); printf '%s\n' "$FAILED" | head -10 | sed 's/^/  failed: /' | tee -a "$REPORT"
  [ "$nb" -gt 10 ] && say_ "  and $((nb-10)) more"
  if ask "  Try restarting them?" safe; then
    for u in $FAILED; do
      # a job that a timer runs (backups, updates) isn't a service that should stay up: running it again now could do harm
      if [ -n "$(T 10 systemctl show -p TriggeredBy --value "$u" 2>/dev/null | grep -o -E '[^ ]+\.timer')" ]; then
        say_ "  $u: a scheduled job whose last run failed. It runs again at its next time. To see why: journalctl -u $u"; continue; fi
      T 30 systemctl reset-failed "$u" >&2 2>&1; T 90 systemctl restart "$u" >&2 2>&1; sleep 2
      st=$(T 10 systemctl is-active "$u" 2>/dev/null)
      if [ "$st" = active ]; then say_ "  $u: running again"
      elif [ "$st" = inactive ]; then say_ "  $u: ran again and finished without an error"
      elif [ "$st" = activating ]; then say_ "  $u: still starting up. Run this again in a few minutes to check it."
      else say_ "  WARNING: $u fails again when it is started. Its last log lines:"; T 20 journalctl -u "$u" -n 4 --no-pager 2>/dev/null | cut -c1-200 | clean_ | sed 's/^/    /' | tee -a "$REPORT"
        if ask "  Disable $u so it stops failing at every startup? It may be something you need." risky; then
          if T 60 systemctl disable "$u" >&2 2>&1; then T 30 systemctl reset-failed "$u" >&2 2>&1; say_ "  switched $u off (turn it back on: systemctl enable $u)"; else say_ "  WARNING: could not switch $u off"; fi; fi
      fi
    done
  fi
fi

# =====================================================================================================
step "Package system health"
if ! have dpkg; then say_ "  not a Debian-family system: skipped"
else
  AUD=$(T 120 dpkg --audit 2>/dev/null | head -5)
  if [ -n "$AUD" ]; then printf '%s\n' "$AUD" | sed 's/^/  /' | tee -a "$REPORT"; fi
  BROKEN=""; have apt-get && ! T 120 apt-get check -q >&2 2>&1 && BROKEN=1
  if [ -z "$AUD$BROKEN" ]; then say_ "  no half-finished installs"
  elif apt_busy; then say_ "  WARNING: another program is installing updates right now. Try again in a few minutes."
  elif ask "  Finish any half-done installs (dpkg --configure -a; apt -f install)?" safe; then
    T 1800 dpkg --configure -a --force-confold >&2 2>&1
    if have apt-get && T 1800 apt-get -f install -y -q --no-remove -o Dpkg::Options::=--force-confold >&2 2>&1; then say_ "  package system repaired"
    else say_ "  WARNING: some installs could not be finished (offline, or a program would have to be removed first: Unbrick doesn't do that). Details are in the report's details log."; fi
  fi
fi

# =====================================================================================================
step "Scheduled tasks that keep re-breaking things (cron and timers)"
# Malware and bad scripts come back by scheduling themselves. Everything added or changed in the last 14 days
# is listed; anything that deletes or changes system files is flagged. Level 2 = clearly malicious (wipes
# system folders, disks or admin files, or downloads and runs code): MODE=auto turns those off. Level 1 =
# changes system files: only a person decides. Turning off always keeps a copy and never deletes the task.
SYS='(/|/etc|/usr|/bin|/sbin|/lib|/lib64|/boot|/var/lib/dpkg|/home|/root)'
level_of() {   # reads a command (or script) on stdin, prints 0, 1 or 2
  local t B="(^|[[:space:];&|(\`'\"])" E="([[:space:];&|)\`'\"]|\$)"; t=$(tr '\n' ';' | tr -s ' \t' '  ')
  if printf '%s' "$t" | grep -q -i -E \
     -e "${B}rm +(-[a-z]*[rf][a-z]* +)+(--[a-z-]+ +)*${SYS}(/\*?)?${E}" -e "${B}rm +(-[a-z-]+ +)*${SYS}/\*" \
     -e "${B}(mkfs(\.[a-z0-9]+)?|wipefs)${E}" -e "${B}dd .*of=/dev/(sd|nvme|mmcblk|vd|hd|xvd)" -e "${B}shred .*(/dev/|/etc/|/usr/|/boot/)" \
     -e "${B}(chmod|chown|chattr) +(-[a-z]*R[a-z]* +|--recursive +)[^;|&]*${SYS}/?${E}" -e "${B}chmod +[0-7]*[0-7]{3} +${SYS}/?${E}" \
     -e "${B}(curl|wget)[^;|]*\| *(sudo +)?(ba|da|z)?sh${E}" -e "base64 +(-d|--decode)[^;]*\| *(sudo +)?(ba|da)?sh${E}" \
     -e "(>|${B}tee( +-a)?) */etc/(sudoers|shadow|passwd|ld\.so\.preload)" -e "${B}sed +-i[^;|&]* /etc/(sudoers|shadow|passwd|ld\.so\.preload)" \
     -e "${B}(cp|mv|ln +-sf?) +[^;|&]+ +/etc/(sudoers|shadow|passwd|ld\.so\.preload)${E}" -e "${B}chattr +\+i"; then echo 2
  elif printf '%s' "$t" | grep -q -i -E \
     -e "${B}(cp|ln|install)( [^;|&]*)? (/etc|/usr|/bin|/sbin|/lib|/boot)/[^ ;|&]* *([;&|>)]|\$)" \
     -e "${B}(rm|unlink|truncate|shred|chmod|chown|chattr|sed +-i|mv)( [^;|&]*)? (/etc|/usr|/bin|/sbin|/lib|/boot)/" \
     -e "(>>?|${B}tee( +-a)?) */(etc|usr|bin|sbin|lib|boot)/" \
     -e "${B}systemctl +(disable|mask|stop) +(--now +)?(ssh|sshd|networkmanager|systemd-resolved|systemd-networkd|ufw|apparmor|unattended-upgrades)" \
     -e "${B}(apt|apt-get|dpkg) +(-y +)?(remove|purge|-r|-P)${E}" -e "${B}iptables +-F" -e "${B}ufw +disable"; then echo 1
  else echo 0; fi
}
recent() { [ -n "$(find "$1" -maxdepth 0 -mtime -14 2>/dev/null)" ]; }
pkg_owned() { have dpkg && dpkg -S "$1" >/dev/null 2>&1; }
script_of() {   # the text a command runs: the command itself, plus a script file it calls
  local c=$1 w; printf '%s\n' "$c"
  for w in $c; do case "$w" in /*) [ -f "$w" ] && [ "$(head -c 2 "$w" 2>/dev/null)" = '#!' ] && head -c 65536 "$w" 2>/dev/null | grep -v '^[[:space:]]*#'; break;; esac; done
}
NJ=0; NF=0; FL_KIND=(); FL_FILE=(); FL_LINE=(); FL_LVL=(); FL_DESC=(); FL_USER=()
consider() {   # kind file line-number user command
  local kind=$1 f=$2 ln=$3 u=$4 cmd=$5 lvl owned=""
  pkg_owned "$f" && owned=1
  lvl=$(script_of "$cmd" | level_of)
  [ -n "$owned" ] && [ "$lvl" = 1 ] && lvl=0          # the system's own housekeeping, as shipped
  case "$(basename "$f")" in unbrick-*|activerepair*) [ "$lvl" = 1 ] && lvl=0;; esac   # Unbrick's own repair timers
  NJ=$((NJ+1))
  if [ "$lvl" != 0 ] || { [ -z "$owned" ] && recent "$f"; }; then
    local tag="added or changed recently"; [ "$lvl" = 1 ] && tag="CHANGES SYSTEM FILES"; [ "$lvl" = 2 ] && tag="ALERT: DESTRUCTIVE"
    local who=""; [ -n "$u" ] && who=" (a user's own)"
    say_ "  - $kind $(printf '%s' "$f" | clean_)$who: $(printf '%s' "$cmd" | clean_)  [$tag]"
  fi
  if [ "$lvl" != 0 ]; then FL_KIND[$NF]=$kind; FL_FILE[$NF]=$f; FL_LINE[$NF]=$ln; FL_LVL[$NF]=$lvl; FL_USER[$NF]=$u; FL_DESC[$NF]="$(printf '%s' "$cmd" | clean_ | cut -c1-80)"; NF=$((NF+1)); fi
}
crontab_lines() {   # file, has-user-column(1/0): prints "line|command"
  awk -v uc="$2" '{ sub(/\r$/,"") } /^[ \t]*(#|$)/ {next} /^[ \t]*[A-Za-z_][A-Za-z0-9_]*[ \t]*=/ {next}
    { n = ($1 ~ /^@/) ? 1 : 5; n += uc; c=""; for (i=n+1;i<=NF;i++) c = c (c==""?"":" ") $i; print NR "|" c }' "$1" 2>/dev/null
}
for f in /etc/crontab /etc/cron.d/*; do [ -f "$f" ] || continue; case "$f" in *.placeholder|*.dpkg-*|*~) continue;; esac
  while IFS='|' read -r ln c; do consider cron "$f" "$ln" "" "$c"; done < <(crontab_lines "$f" 1); done
for f in /var/spool/cron/crontabs/* /var/spool/cron/*; do [ -f "$f" ] || continue
  while IFS='|' read -r ln c; do consider "user cron" "$f" "$ln" "$(basename "$f")" "$c"; done < <(crontab_lines "$f" 0); done
for f in /etc/cron.hourly/* /etc/cron.daily/* /etc/cron.weekly/* /etc/cron.monthly/*; do
  [ -f "$f" ] && [ -x "$f" ] || continue; case "$f" in *.placeholder) continue;; esac
  consider "cron script" "$f" 0 "" "$f"; done
if have systemctl; then
  for tm in $(T 30 systemctl list-unit-files --type=timer --state=enabled --no-legend 2>/dev/null | awk '{print $1}'); do
    uf=$(T 10 systemctl show -p FragmentPath --value "$tm" 2>/dev/null); [ -n "$uf" ] || continue
    svc=$(T 10 systemctl show -p Unit --value "$tm" 2>/dev/null); svc=${svc:-${tm%.timer}.service}
    ex=$(T 10 systemctl cat "$svc" 2>/dev/null | sed -n 's/^ExecStart[^=]*=[-@+!:]*//p' | tr '\n' ';')
    owned=""; pkg_owned "$uf" && owned=1
    # a package's own timer counts as recent only if its file changed
    consider timer "$uf" 0 "" "${ex:-?}"
  done
  for uf in /home/*/.config/systemd/user/*.timer /root/.config/systemd/user/*.timer; do
    [ -f "$uf" ] || continue
    d=$(dirname "$uf"); base=$(basename "$uf"); svcf="$d/${base%.timer}.service"
    ex=$(sed -n 's/^ExecStart[^=]*=[-@+!:]*//p' "$svcf" 2>/dev/null | tr '\n' ';')
    owner=$(stat -c %U "$uf" 2>/dev/null)
    consider "user timer" "$uf" 0 "$owner" "${ex:-?}"
  done
fi
say_ "  $NJ scheduled tasks checked"
[ "$NF" = 0 ] && say_ "  none of them deletes or changes system files"
i=0
while [ $i -lt "$NF" ]; do
  kind=${FL_KIND[$i]}; f=${FL_FILE[$i]}; ln=${FL_LINE[$i]}; lvl=${FL_LVL[$i]}; u=${FL_USER[$i]}
  safety=risky; [ "$lvl" = 2 ] && safety=safe
  [ "$lvl" = 2 ] && say_ "  WARNING: a scheduled task wipes or rewrites system files or downloads and runs code: ${FL_DESC[$i]}"
  [ "$lvl" = 1 ] && say_ "  WARNING: a scheduled task changes system files; if problems keep coming back, this may be why: ${FL_DESC[$i]}"
  if ask "  Turn off that scheduled task (a copy is kept; nothing is deleted)?" $safety; then
    case "$kind" in
      cron|"user cron")
        if backup_file "$f"; then
          tf=$(mktemp 2>/dev/null) && awk -v l="$ln" -v st="$STAMP" 'NR==l{print "#unbrick-off " st ": " $0; next} {print}' "$f" >"$tf" 2>/dev/null || : >"$tf"
          if [ ! -s "$tf" ]; then ok=""   # no room to write the new list: leave the old one alone
          elif [ "$kind" = "user cron" ] && have crontab && crontab -u "$u" "$tf" >&2 2>&1; then ok=1
          elif [ "$kind" = cron ] && write_over "$tf" "$f"; then ok=1; else ok=""; fi
          rm -f "$tf" 2>/dev/null; touch /var/spool/cron/crontabs /etc/cron.d 2>/dev/null
          [ -n "$ok" ] && say_ "  FIXED: scheduled task switched off (copy in $BK)" || say_ "  WARNING: could not change that scheduled task"
        fi;;
      "cron script")
        backup_file "$f" && chmod a-x "$f" 2>/dev/null && say_ "  FIXED: scheduled script switched off (it no longer runs; copy in $BK)";;
      timer)
        tm=$(basename "$f"); backup_file "$f"
        T 60 systemctl disable --now "$tm" >&2 2>&1; T 30 systemctl stop "${tm%.timer}.service" >&2 2>&1
        systemctl is-enabled -q "$tm" 2>/dev/null && say_ "  WARNING: could not switch off $tm" || say_ "  FIXED: timer $tm switched off (turn back on: systemctl enable --now $tm)";;
      "user timer")
        tm=$(basename "$f"); d=$(dirname "$f"); moved=""
        for w in "$d"/*.target.wants/"$tm"; do [ -L "$w" ] || continue; mkdir -p "$BK/user-timers" 2>/dev/null && mv -f "$w" "$BK/user-timers/" 2>/dev/null && moved=1; done
        [ -n "$u" ] && T 20 systemctl --user -M "$u@" stop "$tm" >&2 2>&1
        [ -n "$moved" ] && say_ "  FIXED: a user's timer $tm switched off (it won't start again; its link is kept in $BK)" || say_ "  WARNING: could not switch off the user timer $tm";;
    esac
  fi
  i=$((i+1))
done

# =====================================================================================================
step "Internet and name lookups (DNS)"
NM=""; have nmcli && [ -n "$(systemctl list-unit-files NetworkManager.service --no-legend 2>/dev/null)" ] && NM=1
RSD=""; [ -n "$(systemctl list-unit-files systemd-resolved.service --no-legend 2>/dev/null)" ] && RSD=1
ROUTE=""; [ -n "$(ip route show default 2>/dev/null)$(ip -6 route show default 2>/dev/null)" ] && ROUTE=1
[ -n "$CHROOT" ] && { NM=""; RSD=""; say_ "  this system isn't running right now, so its connection and name lookups were not checked"; }
if [ -z "$CHROOT$ROUTE" ]; then
  say_ "  WARNING: not connected to any network. Check the cable or Wi-Fi."
fi
if [ -n "$NM" ]; then
  # servers and Pis are often connected another way on purpose: starting NetworkManager there could cut them off
  if ! systemctl is-active -q NetworkManager 2>/dev/null; then
    other=""; for u in systemd-networkd dhcpcd networking connman wicked; do systemctl is-active -q "$u" 2>/dev/null && other=$u; done
    if [ -n "$ROUTE$other" ]; then say_ "  NetworkManager is installed but not used here (the network is run by ${other:-something else}): left as it is"; NM=""; fi
  fi
  if [ -n "$NM" ] && ! systemctl is-active -q NetworkManager 2>/dev/null; then
    say_ "  WARNING: the network manager (NetworkManager) isn't running, so the computer won't connect by itself"
    ask "  Start NetworkManager?" safe && T 60 systemctl enable --now NetworkManager >&2 2>&1 && sleep 5 && systemctl is-active -q NetworkManager 2>/dev/null && say_ "  FIXED: NetworkManager running again (network restored)"
  fi
  if systemctl is-active -q NetworkManager 2>/dev/null; then
    [ "$(T 10 nmcli networking 2>/dev/null)" = disabled ] && { say_ "  WARNING: networking is switched off in NetworkManager"
      ask "  Switch networking back on?" safe && T 20 nmcli networking on >&2 2>&1 && sleep 5 && say_ "  FIXED: networking switched back on (network restored)"; }
    case "$(T 20 nmcli networking connectivity check 2>/dev/null)" in
      full) say_ "  NetworkManager: connected to the internet";;
      portal) say_ "  WARNING: a sign-in page (hotel, cafe or guest Wi-Fi) is blocking the internet. Open a web browser and sign in.";;
      limited) say_ "  WARNING: connected to the network, but it doesn't reach the internet (check the router)";;
      none) say_ "  WARNING: NetworkManager has no network connection";;
    esac
  fi
fi
RC=/etc/resolv.conf; RCBAD=""
if [ -L "$RC" ] && [ ! -e "$RC" ]; then RCBAD="points to a file that doesn't exist ($(readlink "$RC" 2>/dev/null))"
elif [ ! -e "$RC" ]; then RCBAD="is missing"
elif ! grep -q -E '^[[:space:]]*nameserver[[:space:]]+[0-9a-fA-F:.]+' "$RC" 2>/dev/null; then RCBAD="lists no name servers"
fi
[ -n "$CHROOT" ] && RCBAD=""
IPOK=""; DNSOK=""; [ -z "$CHROOT" ] && { net_ip_ok && IPOK=1; dns_ok && DNSOK=1; }
[ "$RCBAD" = "lists no name servers" ] && [ -n "$DNSOK" ] && RCBAD=""   # lookups work without them (a name server on this computer)
[ -n "$RCBAD" ] && say_ "  WARNING: the name lookup settings file ($RC) $RCBAD"
IMM=""; [ -f "$RC" ] && [ ! -L "$RC" ] && have lsattr && lsattr -d "$RC" 2>/dev/null | awk '{print $1}' | grep -q i && IMM=1
[ -n "$IMM" ] && say_ "  note: $RC is locked against changes. People do this on purpose to keep their own name servers; if nobody here did, malware may have."
# /etc/hosts redirects for update and security sites are a classic malware trick
# (not counted: a company's or home's own update server on the local network, and blocked usage statistics)
HB=$(awk '!/^[ \t]*#/ && NF>=2 && $1 !~ /^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.|f[cd])/ { for (i=2;i<=NF;i++) if ($i ~ /^#/) break; else if ($i !~ /^(metrics|popcon|motd|geoip|daisy|errors|stats|analytics|telemetry)\./ && $i ~ /(^|\.)(debian\.org|ubuntu\.com|raspberrypi\.(com|org)|canonical\.com|clamav\.net|virustotal\.com|nomoreransom\.org|launchpad\.net)$/) { print NR; break } }' /etc/hosts 2>/dev/null)
HL=""; [ -f /etc/hosts ] && ! grep -q -E '^[[:space:]]*(127\.0\.0\.1|::1)[[:space:]].*\blocalhost\b' /etc/hosts 2>/dev/null && HL=1
[ -n "$HB" ] && say_ "  WARNING: /etc/hosts redirects update or security websites ($(printf '%s\n' $HB | wc -l | tr -d ' ') line(s)): updates and virus definitions may be blocked or faked"
[ -n "$HL" ] && say_ "  WARNING: /etc/hosts has no 'localhost' line; some programs fail without it"
if [ -n "$HB$HL" ] && ask "  Repair /etc/hosts (a copy is kept)?" safe && backup_file /etc/hosts; then
  tf=$(mktemp 2>/dev/null) && awk -v bad=" $(echo $HB) " -v st="$STAMP" 'index(bad," " NR " "){print "#unbrick-off " st ": " $0; next} {print}' /etc/hosts >"$tf" 2>/dev/null || { rm -f "$tf"; tf=/dev/null; }
  [ -n "$HL" ] && printf '127.0.0.1\tlocalhost\n::1\tlocalhost ip6-localhost ip6-loopback\n' >>"$tf"
  write_over "$tf" /etc/hosts && say_ "  FIXED: /etc/hosts repaired" || say_ "  WARNING: could not change /etc/hosts"; [ "$tf" = /dev/null ] || rm -f "$tf"
fi
if [ -n "$CHROOT" ]; then :
elif [ -n "$DNSOK" ] && [ -z "$RCBAD" ]; then say_ "  name lookups work"
elif [ -z "$IPOK" ] && [ -z "$RCBAD" ]; then say_ "  no internet right now, so name lookups can't be tested (check the cable, Wi-Fi or router)"
else
  [ -z "$DNSOK" ] && [ -n "$IPOK" ] && say_ "  WARNING: the internet works but names don't (web addresses fail): name lookup (DNS) is broken"
  if ask "  Repair name lookups (the current settings are kept as a copy)?" safe; then
    [ -n "$IMM" ] && chattr -i "$RC" 2>/dev/null
    RCWAS=$(readlink "$RC" 2>/dev/null)
    [ -e "$RC" ] || [ -L "$RC" ] && backup_file "$RC"
    # someone who switched systemd-resolved off runs their own name server: don't switch it back on
    if [ -n "$RSD" ] && { systemctl is-active -q systemd-resolved 2>/dev/null || systemctl is-enabled -q systemd-resolved 2>/dev/null || readlink "$RC" 2>/dev/null | grep -q systemd/resolve; }; then
      systemctl is-active -q systemd-resolved 2>/dev/null || T 60 systemctl enable --now systemd-resolved >&2 2>&1
      sleep 2
      for t in /run/systemd/resolve/stub-resolv.conf /run/systemd/resolve/resolv.conf; do
        if [ -e "$t" ]; then
          if [ -n "$RCBAD" ] || [ -z "$DNSOK" ]; then rm -f "$RC" 2>/dev/null; ln -s "../${t#/}" "$RC" 2>/dev/null || ln -s "$t" "$RC" 2>/dev/null; fi
          break
        fi
      done
    elif [ -n "$NM" ] && systemctl is-active -q NetworkManager 2>/dev/null; then
      [ -n "$RCBAD" ] && rm -f "$RC" 2>/dev/null; T 60 systemctl restart NetworkManager >&2 2>&1; sleep 8
    elif have resolvconf; then T 30 resolvconf -u >&2 2>&1
    elif have dhcpcd && systemctl is-active -q dhcpcd 2>/dev/null; then T 60 systemctl restart dhcpcd >&2 2>&1; sleep 8
    fi
    ok=""; for i in 1 2 3; do dns_ok && { ok=1; break; }; sleep 3; done
    [ -z "$IPOK" ] && net_ip_ok && IPOK=1
    # it didn't help: put the person's own settings back
    if [ -z "$ok" ] && [ -z "$RCBAD" ] && [ "$(readlink "$RC" 2>/dev/null)" != "$RCWAS" ]; then
      for c in "$LBK/etc__resolv.conf" "$BK/etc__resolv.conf"; do { [ -e "$c" ] || [ -L "$c" ]; } && rm -f "$RC" && cp -a "$c" "$RC" && break; done
      [ -n "$IMM" ] && chattr +i "$RC" 2>/dev/null
    fi
    if [ -n "$ok" ]; then say_ "  FIXED: name lookups restored"
    elif [ -z "$IPOK" ]; then say_ "  name lookup settings put back; they can't be tested until the internet connection is back (check the cable, Wi-Fi or router)"
    elif ask "  Still broken. Use public name servers (1.1.1.1 and 9.9.9.9) until the network settings are sorted out?" risky; then
      backup_file "$RC"; rm -f "$RC" 2>/dev/null; printf '# written by Unbrick %s; the original is in %s\nnameserver 1.1.1.1\nnameserver 9.9.9.9\n' "$STAMP" "$BK" >"$RC" 2>/dev/null
      dns_ok && say_ "  FIXED: name lookups restored using public name servers" || say_ "  WARNING: name lookups still fail: a firewall or the router may be blocking them"
    else say_ "  WARNING: name lookups still fail. Restart the router, then run this again."; fi
  fi
fi

# =====================================================================================================
step "Virus scan (ClamAV)"
CLAM=$(command -v clamscan 2>/dev/null)
PC="$STICK/Tools/Linux/clamav-$(uname -m 2>/dev/null)"   # portable copy on the stick: nothing to install
if [ -z "$CLAM" ] && [ -x "$PC/bin/clamscan" ]; then CLAM="$PC/bin/clamscan"; export LD_LIBRARY_PATH="$PC/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"; export CVD_CERTS_DIR="$PC/etc/certs"; fi
if [ -n "$CLAM" ]; then
  mkdir -p "$QDIR" 2>/dev/null || QDIR=$(mktemp -d 2>/dev/null)
  DBA=(); [ -d "$STICK/Tools/clamav-db" ] && DBA=("--database=$STICK/Tools/clamav-db")
  SCAN_DIRS=(); for d in /home /root /tmp /var/tmp /opt /usr/local; do [ -d "$d" ] && SCAN_DIRS+=("$d"); done
  NFOUND=0; RCF="$TMPD/clam.rc"; echo 0 >"$RCF"; CLAMOK=1
  # the scanner keeps its whole virus list in memory (about 6 times the list's size): on a small computer that freezes everything
  dbk=$(du -sLk "${DBA[0]:+$STICK/Tools/clamav-db}" 2>/dev/null | cut -f1); [ -n "$dbk" ] || dbk=$(du -sLk /var/lib/clamav 2>/dev/null | cut -f1)
  memk=$(awk '/^(MemAvailable|SwapFree):/{s+=$2} END{print s+0}' /proc/meminfo 2>/dev/null)
  if [ "${memk:-0}" -gt 0 ] && [ $(( ${dbk:-0} * 6 )) -gt "$memk" ]; then CLAMOK=""
    say_ "  WARNING: not enough free memory for the virus scan (about $(( dbk*6/1024 )) MB needed, $((memk/1024)) MB free), so it was skipped. Close programs and try again, or scan this disk from another computer."; fi
  [ -n "$CLAMOK" ] && while IFS= read -r line; do
    case "$line" in *" FOUND") ;; *) continue;; esac
    f="${line%: *}"; sig="${line##*: }"; sig="${sig% FOUND}"; NFOUND=$((NFOUND+1))
    say_ "  FOUND: $sig in $f"
    # one bad message must not cost someone their whole mailbox or virtual computer; and no zip program means no safe copy
    case "$(printf '%s' "$f" | tr 'A-Z' 'a-z')" in
      *.pst|*.ost|*.mbox|*.mbx|*/.thunderbird/*|*/mail/*|*/maildir/*|*/evolution/*|*.vdi|*.vmdk|*.vhd|*.vhdx|*.qcow2|*.ova|*.img|*.iso)
        say_ "    this is a mailbox or a disk image with other things in it, so it was left in place. Delete the bad message or file inside it yourself."; continue;; esac
    if [ "$MODE" != scan ] && ! have zip; then say_ "    left in place: the 'zip' program is missing, so no safe copy could be kept"; continue; fi
    if [ "$MODE" = ask ] && { : </dev/tty; } 2>/dev/null; then bash "$STICK/ScanAndFix/quarantine.sh" "$f" "$sig" "$QDIR" "$REPORT" </dev/tty 2>/dev/tty
    else bash "$STICK/ScanAndFix/quarantine.sh" "$f" "$sig" "$QDIR" "$REPORT" </dev/null; fi
  done < <(T 7200 nice -n 19 "$CLAM" "${DBA[@]}" -r -i --no-summary --exclude-dir=Quarantine "${SCAN_DIRS[@]}" 2>"$QDIR/scan-errors.txt"; echo $? >"$RCF")
  crc=$(cat "$RCF" 2>/dev/null)
  if [ -z "$CLAMOK" ]; then :
  elif [ "$crc" = 124 ]; then say_ "  WARNING: the virus scan was stopped after 2 hours, so not everything was checked"
  elif [ "${crc:-0}" -gt 2 ]; then say_ "  WARNING: the virus scan stopped early (code $crc), so not everything was checked"
  elif grep -q -E "Error|ERROR|Broken" "$QDIR/scan-errors.txt" 2>/dev/null; then
    cat "$QDIR/scan-errors.txt" >&2
    say_ "  WARNING: the virus scan could not run properly (its virus list may be missing or out of date). Run Prepare with the internet on to refresh it."
  elif [ "$NFOUND" = 0 ]; then say_ "  nothing found"; fi
  rmdir "$QDIR" 2>/dev/null; [ -s "$QDIR/scan-errors.txt" ] || rm -f "$QDIR/scan-errors.txt" 2>/dev/null; rmdir "$QDIR" 2>/dev/null
else say_ "  no virus scanner for $(uname -m 2>/dev/null) on this stick"; fi

# =====================================================================================================
say_ ""; say_ "[ransomware] Locked files"
HOMES=(); while IFS= read -r h; do [ -d "$h" ] && HOMES+=("$h"); done < <(getent passwd 2>/dev/null | awk -F: '$3>=500 && $3<60000 && $6 ~ /^\/home/ {print $6}')
if [ ${#HOMES[@]} = 0 ]; then say_ "  no user folders to check"
elif [ "$MODE" = scan ] || [ -z "$PY" ]; then
  L=$(T 300 find "${HOMES[@]}" -type f \( -name "*.locked" -o -name "*.encrypted" \) >"$TMPD/locked" 2>/dev/null; [ $? = 124 ] && echo TIMEOUT >"$TMPD/slow"; head -5 "$TMPD/locked")
  [ -n "$L" ] && printf '%s\n' "$L" | clean_ | sed 's/^/  locked: /' | tee -a "$REPORT" || { [ -e "$TMPD/slow" ] && say_ "  WARNING: too many files to look through in 5 minutes, so not all were checked" || say_ "  no locked files"; }
  [ -z "$PY" ] && [ "$MODE" != scan ] && [ -n "$L" ] && say_ "  WARNING: unlocking needs python3 (see step 1)"
else
  T 3600 python3 "$STICK/ScanAndFix/unlock.py" "$STICK" "${HOMES[@]}" 2>/dev/null | tee -a "$REPORT"
  T 600 python3 "$STICK/ScanAndFix/canary.py" "$STICK" 2>/dev/null | tee -a "$REPORT"
fi

say_ ""; say_ "[Scam check] (remote control, hijacked web settings, planted certificates)"; [ -z "$PY" ] && say_ "  not checked: this needs python3"; [ -n "$PY" ] && T 900 python3 "$STICK/ScanAndFix/scamcheck.py" --stick "$STICK" 2>/dev/null | grep -v "^\[Scam check\]" | tee -a "$REPORT"
say_ ""; say_ "Done. Report saved to $REPORT"
[ -d "$BK" ] && say_ "Copies of every system file that was changed: $BK (and $LBK on this computer)"
if [ "$MODE" = ask ] && { : </dev/tty; } 2>/dev/null; then
  a=""; read -r -p "Ask an AI (Claude or ChatGPT) to help fix what was found? [y/N] " a </dev/tty 2>/dev/tty
  case "$a" in [yY]*) bash "$STICK/ScanAndFix/ai-help.sh" "$REPORT" 2>/dev/tty;; esac
fi
exit 0
