#!/bin/bash
# Auto-start on plug-in, for Mac and Linux (Windows: autostart-install.ps1).
#
#   sudo bash autostart-install.sh install [--yes]   one-time set-up, run from the stick you want to trust
#   sudo bash autostart-install.sh uninstall         turn auto-start off and remove everything it added
#   bash autostart-install.sh status                 is it on, and what happened last
#
# After install, plugging in a stick named "Unbrick" with MANIFEST.sha256 at its root starts
# Scan and Fix in automatic mode (MODE=auto) with no clicks, and tells the logged-in user.
#
# Security: only a stick whose repair files match the fingerprints recorded at install time is run.
# The files are copied to a folder only the system can write, checked there and run from there,
# so nothing on the stick (which any user can write to) can change after the check. A different
# stick that is merely named Unbrick runs nothing.
#
# Internal: "run [device]" is what the plug-in trigger calls (udev + systemd on Linux,
# a LaunchDaemon with StartOnMount on the Mac). It is never run from the stick itself.

set -u
umask 022
PATH=/usr/sbin:/usr/bin:/sbin:/bin; export PATH    # nothing a normal user can write to
LC_ALL=C; export LC_ALL
SELF="$0"
LABEL=unbrick
NL='
'
OS=$(uname -s)
case "$OS" in
  Darwin)
    BASE="/Library/Application Support/Unbrick-AutoStart"; CONF="$BASE"; BIN="$BASE/unbrick-autostart"; VAR="$BASE/work"   # VAR is root-only; CONF stays readable for status
    LOG=/Library/Logs/Unbrick-AutoStart.log; JOB=com.unbrick.autostart; PLIST=/Library/LaunchDaemons/$JOB.plist
    SCAN="ScanAndFix/Mac - Scan and Fix.command"; SCOPE="ScanAndFix Tools/Mac/clamav Tools/Mac/clamav-legacy";;   # every program the repair can start
  Linux)
    CONF=/etc/unbrick-autostart; BIN=/usr/local/lib/unbrick-autostart/unbrick-autostart; VAR=/var/lib/unbrick-autostart
    LOG=/var/log/unbrick-autostart.log
    RULE=/etc/udev/rules.d/99-unbrick-autostart.rules; UNIT=/etc/systemd/system/unbrick-autostart@.service
    SCAN="ScanAndFix/Linux and Pi - Scan and Fix.sh"; SCOPE="ScanAndFix Tools/Linux/clamav-$(uname -m)";;
  *) echo "On Windows, use autostart-install.ps1 instead."; exit 1;;
esac
TRUSTED="$CONF/trusted.sha256"
CUR_STAGE=""

say() { printf '%s\n' "$*"; }
log() {   # one plain line to the log (and to the journal on Linux); never file contents or names of people/computers
  if [ "$(id -u)" = 0 ]; then printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "$LOG" 2>/dev/null; fi
  [ "$OS" = Linux ] && [ "${RUNNING:-0}" = 1 ] && printf '%s\n' "$*"   # the journal
  return 0
}
trim_log() { [ -f "$LOG" ] && [ "$(wc -c < "$LOG")" -gt 262144 ] && { tail -n 1000 "$LOG" > "$LOG.tmp" && mv -f "$LOG.tmp" "$LOG"; }; return 0; }
lower() { printf '%s' "$1" | tr '[:upper:]' '[:lower:]'; }
sha_of() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum < "$1" | awk '{print $1}'
  else shasum -a 256 < "$1" | awk '{print $1}'; fi
}
sums_of() {   # sums_of FOLDER < names: "fingerprint  name" for each file, in one go (one program per file is slow on a Mac)
  (cd "$1" 2>/dev/null && tr '\n' '\0' | if command -v sha256sum >/dev/null 2>&1; then xargs -0 sha256sum; else xargs -0 shasum -a 256; fi | sed 's/^\([0-9a-f]\{64\}\) \*/\1  /')
}
with_timeout() {   # with_timeout SECONDS command...   (exit 124 or 142 when it ran out of time)
  local s="$1"; shift
  if command -v timeout >/dev/null 2>&1; then timeout "$s" "$@"
  else perl -e 'alarm shift @ARGV; exec @ARGV or exit 127' "$s" "$@"; fi
}
is_junk() {   # files that operating systems drop on sticks by themselves
  case "${1##*/}" in .DS_Store|._*|Thumbs.db|[Dd]esktop.ini) return 0;; esac
  case "/$1/" in */__pycache__/*) return 0;; esac
  return 1
}
safe_rel() {
  case "$1" in ""|/*|*\\*) return 1;; esac
  case "/$1/" in */../*|*/./*|*//*) return 1;; esac
  return 0
}
is_scope_root() { local s; for s in $SCOPE; do [ "$1" = "$s" ] && return 0; done; return 1; }
is_scope_parent() { local s; for s in $SCOPE; do case "$s/" in "$1"/*) return 0;; esac; done; return 1; }   # e.g. Tools, Tools/Linux
mount_of() { df -P "$1" 2>/dev/null | sed -n '2s/^.*% *//p'; }   # the stick itself, when Unbrick is in its "System files" folder
fs_ok() {   # FAT32 and exFAT only: they can't hold links, so nothing on the stick can point the repair at system folders
  local t
  if [ "$OS" = Darwin ]; then t=$(diskutil info "$(mount_of "$1")" 2>/dev/null | sed -n 's/^ *Type (Bundle): *//p' | head -1)
  else t=$(findmnt -n -o FSTYPE -M "$(mount_of "$1")" 2>/dev/null | head -1); fi
  case "$t" in vfat|exfat|msdos) return 0;; esac
  return 1
}
trusted_bin() {   # owned by root and not writable by anyone else, so a normal user can't swap it
  [ -x "$1" ] || return 1
  local p; p=$(ls -lnLd "$1" 2>/dev/null | awk '{print $1" "$3}')
  case "$p" in ?????w*|????????w*) return 1;; esac
  [ "${p#* }" = 0 ]
}
system_python() {
  if [ "$OS" = Darwin ]; then
    local d; d=$(xcode-select -p 2>/dev/null) || return 1   # never touch the /usr/bin/python3 stub: it pops up an installer
    trusted_bin "$d/usr/bin/python3" && { printf '%s\n' "$d/usr/bin/python3"; return 0; }
  else trusted_bin /usr/bin/python3 && { printf '%s\n' /usr/bin/python3; return 0; }; fi
  return 1
}

# ---------- fingerprints ----------
normalize_manifest() {   # "hash  path" lines (sha256sum or shasum style) -> "hash<TAB>path"
  awk '{ sub(/\r$/, ""); h = substr($0, 1, 64)
         if (length($0) < 66 || h !~ /^[0-9a-fA-F]+$/ || length(h) != 64 || substr($0, 65, 1) != " ") next
         c = substr($0, 66, 1); p = (c == " " || c == "*") ? substr($0, 67) : substr($0, 66)
         gsub(/\\/, "/", p); sub(/^\.\//, "", p); print tolower(h) "\t" p }' "$1"
}
manifest_hash() { P="$2" awk -F'\t' '$2 == ENVIRON["P"] { print $1; exit }' "$1"; }
list_scope() {   # every file in the parts of the stick that auto-start runs
  local r
  for r in $SCOPE; do [ -d "$1/$r" ] && (cd "$1" && find "$r" -type f -print); done |
    while IFS= read -r rel; do is_junk "$rel" || printf '%s\n' "$rel"; done | sort
}

# ---------- staging: copy, check, run from a folder only root can write ----------
stage_files() {   # stage_files STICK STAGE -> 0 ok, 1 not the trusted stick, 2 couldn't read
  local line rel src dst n=0
  while IFS= read -r line; do
    rel=${line#*  }
    safe_rel "$rel" || return 1
    src="$1/$rel"; dst="$2/$rel"
    if [ ! -f "$src" ] || [ -L "$src" ]; then log "not run: the stick is missing a trusted file ($rel)"; return 1; fi
    mkdir -p "${dst%/*}" || return 2
    cat "$src" > "$dst" 2>/dev/null || { log "not run: a file on the stick couldn't be read ($rel)"; return 2; }
    chmod 755 "$dst"
    n=$((n+1))
  done < "$TRUSTED"
  # the copies are checked, not the stick's own files, and every trusted line has to come back exactly as it was recorded
  while IFS= read -r line; do printf '%s\n' "${line#*  }"; done < "$TRUSTED" | sums_of "$2" > "$2/.sums"
  line=$(awk 'NR == FNR { got[$0] = 1; next } !($0 in got) { print; exit }' "$2/.sums" "$TRUSTED") || { log "not run: the stick's files couldn't be checked"; return 1; }
  rel=${line#*  }
  if [ ! -s "$2/.sums" ] || [ -n "$line" ]; then log "not run: a file on the stick differs from the trusted copy ($rel)"; return 1; fi
  rm -f "$2/.sums"
  [ "$n" -gt 0 ] && [ -f "$2/$SCAN" ] || { log "not run: no trusted repair script"; return 1; }
  log "checked $n files against the trusted fingerprints: all match"
  return 0
}
link_overlay() {   # make STAGE look like the stick: everything not staged is a link to the stick
  local src="$1" dst="$2" pre="$3" e n r
  for e in "$src"/*; do
    [ -e "$e" ] || [ -L "$e" ] || continue
    n=${e##*/}; r="$pre$n"
    is_scope_root "$r" && continue          # only verified copies live here, never stick files
    [ "$r" = Prepared ] && continue         # offline packages get installed as root: not without a person present
    if is_scope_parent "$r" && [ -d "$e" ] && [ ! -L "$e" ]; then   # never link a folder that holds a scope folder:
      [ -d "$dst/$n" ] || mkdir "$dst/$n" || continue               # a scope folder missing at install would show through it
      [ -L "$dst/$n" ] || link_overlay "$e" "$dst/$n" "$r/"; continue
    fi
    if [ -d "$dst/$n" ] && [ ! -L "$dst/$n" ]; then [ -d "$e" ] && link_overlay "$e" "$dst/$n" "$r/"; continue; fi
    [ -e "$dst/$n" ] || [ -L "$dst/$n" ] || ln -s "$e" "$dst/$n"
  done
}
cleanup_stage() {
  local s="$CUR_STAGE"; CUR_STAGE=""
  case "$s" in "$VAR"/stage.*) ;; *) return 0;; esac
  [ -d "$s" ] || return 0
  find "$s" -type l -exec rm -f {} + 2>/dev/null   # links first, so nothing on the stick is ever touched
  rm -rf "$s" 2>/dev/null
}
run_selfcheck() {   # the stick's own check (selfcheck.py), run from the verified copy; 0 go ahead, 1 stop
  [ -f "$1/ScanAndFix/selfcheck.py" ] || return 0
  local py rc; py=$(system_python) || { log "self-check skipped: no system Python"; return 0; }
  (cd "$1" && with_timeout 900 "$py" -I -B "$1/ScanAndFix/selfcheck.py" verify --stick "$2" </dev/null >/dev/null 2>&1); rc=$?
  case $rc in   # selfcheck.py verify: 0 all good, 1 something outside the repair scripts differs, 2 can't check, 3 repair scripts altered
    0) log "stick self-check passed";;
    1) log "stick self-check: some files outside the repair scripts differ (going ahead; the repair files were checked)";;
    3) log "not run: the stick's self-check found altered repair scripts"; return 1;;
    124|142) log "stick self-check took too long; skipped (the repair files were already checked)";;
    *) log "stick self-check couldn't finish; skipped (the repair files were already checked)";;
  esac
  return 0
}

# ---------- notifications ----------
notify() {
  log "message: $1"
  if [ "$OS" = Darwin ]; then
    local u uid; u=$(stat -f %Su /dev/console 2>/dev/null)
    case "$u" in ""|root|loginwindow) return 0;; esac
    uid=$(id -u "$u" 2>/dev/null) || return 0
    with_timeout 20 launchctl asuser "$uid" sudo -u "$u" osascript -e 'on run argv' \
      -e 'display notification (item 2 of argv) with title (item 1 of argv)' -e 'end run' "Unbrick" "$1" >/dev/null 2>&1
    return 0
  fi
  local b uid u sent=0
  if command -v notify-send >/dev/null 2>&1; then
    for b in /run/user/*/bus; do
      [ -S "$b" ] || continue
      uid=${b#/run/user/}; uid=${uid%/bus}
      [ "$uid" -ge 1000 ] 2>/dev/null || continue
      u=$(id -nu "$uid" 2>/dev/null) || continue
      with_timeout 10 runuser -u "$u" -- env DBUS_SESSION_BUS_ADDRESS="unix:path=$b" \
        notify-send -a Unbrick -i drive-removable-media "Unbrick" "$1" >/dev/null 2>&1 && sent=1
    done
  fi
  [ $sent = 1 ] || { command -v wall >/dev/null 2>&1 && printf 'Unbrick: %s\n' "$1" | with_timeout 10 wall >/dev/null 2>&1; }
  return 0
}

# ---------- one plugged-in stick ----------
process_stick() {   # process_stick MOUNTPOINT [remount-command...]  (the command makes a read-only mount writable)
  local mnt="$1" rc d n e home="" done_ok=0; shift
  [ -f "$mnt/System files/MANIFEST.sha256" ] && mnt="$mnt/System files"
  [ -f "$mnt/MANIFEST.sha256" ] || { log "ignored a stick named Unbrick without MANIFEST.sha256"; return 0; }
  if ! fs_ok "$mnt"; then log "not run: the stick isn't formatted FAT32 or exFAT"
    notify "This Unbrick stick isn't formatted FAT32 or exFAT, so nothing was run. Rebuild it with build.sh, or start Unbrick by hand."
    return 0; fi
  mkdir -p "$VAR" && chmod 700 "$VAR"
  CUR_STAGE=$(mktemp -d "$VAR/stage.XXXXXX") || { log "couldn't make a working folder"; return 0; }
  stage_files "$mnt" "$CUR_STAGE"; rc=$?
  if [ $rc = 1 ]; then cleanup_stage
    notify "This Unbrick stick isn't the one auto-start was set up with, so nothing was run. If it's yours and you updated it, open Unbrick from it and turn on 'Start when plugged in' again."
    return 0; fi
  if [ $rc != 0 ]; then cleanup_stage; notify "Unbrick couldn't read the stick. Unplug it and plug it in again."; return 0; fi
  link_overlay "$mnt" "$CUR_STAGE" ""
  if ! run_selfcheck "$CUR_STAGE" "$mnt"; then cleanup_stage
    notify "This Unbrick stick failed its self-check, so nothing was run. Open Unbrick by hand to check the stick."
    return 0; fi
  if [ $# -gt 0 ]; then "$@" >/dev/null 2>&1 || log "the stick stays read-only, so the report can't be saved on it"; fi
  for d in Reports Quarantine Recovered; do   # folders the repair writes to must be on the stick, not in the working folder
    [ -d "$mnt/$d" ] || mkdir -p "$mnt/$d" 2>/dev/null
    [ -d "$mnt/$d" ] && [ ! -e "$CUR_STAGE/$d" ] && ln -s "$mnt/$d" "$CUR_STAGE/$d"
  done
  # the repair quarantines files and in auto mode removes the originals: only start when its copies can be saved
  local probe="$mnt/Reports/.unbrick-write-test.$$" avail
  if ! ( : > "$probe" ) 2>/dev/null; then cleanup_stage; log "not run: the stick can't be written to"
    notify "Unbrick can't save anything on this stick (it's locked or read-only), so nothing was run. Check the stick's lock switch, then plug it in again."
    return 0; fi
  rm -f "$probe"
  avail=$(df -Pk "$mnt" 2>/dev/null | awk 'NR==2 {print $4}')
  if [ "${avail:-0}" -lt 262144 ] 2>/dev/null; then cleanup_stage; log "not run: less than 256 MB free on the stick"
    notify "The Unbrick stick is nearly full, so nothing was run. Free at least 256 MB on it (old Reports or Quarantine), then plug it in again."
    return 0; fi
  if [ "$OS" = Darwin ]; then   # scan the person at the screen, not root's empty home folder
    local u; u=$(stat -f %Su /dev/console 2>/dev/null)
    case "$u" in ""|root|loginwindow) ;; *) home=$(dscl . -read "/Users/$u" NFSHomeDirectory 2>/dev/null | sed -e 's/^NFSHomeDirectory://' -e 's/^ *//' | grep . | head -1);; esac
  fi
  notify "Unbrick is checking and repairing this computer. Leave the stick plugged in; you'll get a message when it's done."
  log "repair started"
  (cd "$CUR_STAGE" || exit 1
   export MODE=auto PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1;   # runs as administrator with the person's HOME: nothing from their own Python folder may load
   [ -n "$home" ] && export HOME="$home"
   with_timeout 14400 bash "$CUR_STAGE/$SCAN" </dev/null >/dev/null 2>&1); rc=$?
  # the scan's last report line names the folder it ran from, which is unique to this run
  if grep -l -F "Done. Report saved to $CUR_STAGE/" "$mnt"/Reports/*.txt >/dev/null 2>&1; then done_ok=1; log "repair finished: report complete"
  else done_ok=0; log "repair stopped before the end (exit code $rc)"; fi
  for e in "$CUR_STAGE"/*; do   # anything the repair saved outside the linked folders goes back to the stick
    n=${e##*/}
    [ -e "$e" ] && [ ! -L "$e" ] || continue
    case "$n" in ScanAndFix|Tools) continue;; esac
    cp -R "$e" "$mnt/" 2>/dev/null && log "saved $n to the stick"
  done
  sync; cleanup_stage
  if [ $done_ok = 1 ]; then notify "Unbrick finished. The report is on the stick, in the Reports folder.${LAST_WORDS:-}"
  else notify "Unbrick stopped before the end. The report on the stick shows how far it got; run Scan and Fix by hand to try again."; fi
  return 0
}

drop_mount() {   # drop_mount DIR: unmount our private view of the stick (lazily if something still holds it)
  findmnt -n -M "$1" >/dev/null 2>&1 && { umount "$1" 2>/dev/null || umount -l "$1" 2>/dev/null; }
  rmdir "$1" 2>/dev/null; return 0
}
run_linux() {
  local dev="${1:-}" mnt umnt rw=0 mnt_failed=0 i
  case "$dev" in ""|*[!A-Za-z0-9._-]*) exit 0;; esac
  [ -b "/dev/$dev" ] && [ -f "$TRUSTED" ] || exit 0
  mkdir -p /run/unbrick && chmod 755 /run/unbrick; trim_log
  exec 9>/run/unbrick/autostart.lock; flock -w 18000 9 || exit 0   # one repair at a time
  for d in "$VAR"/stage.*; do CUR_STAGE="$d"; cleanup_stage; done   # left over from a power cut
  log "stick plugged in ($dev)"
  if ls /run/user/*/bus >/dev/null 2>&1; then   # someone is logged in: give their desktop a moment to open the stick
    for i in 1 2 3 4 5 6 7 8 9 10; do umnt=$(findmnt -n -o TARGET -S "/dev/$dev" 2>/dev/null | head -1); [ -n "$umnt" ] && break; sleep 1; done
  fi
  umnt=$(findmnt -n -o TARGET -S "/dev/$dev" 2>/dev/null | head -1)
  # always work through a private mount under /run/unbrick that only root controls and that can't run programs,
  # so nobody can swap the folder the repair writes to for another disk while it runs
  mnt="/run/unbrick/$dev"; drop_mount "$mnt"; mkdir -p "$mnt"
  if [ -n "$umnt" ]; then   # the desktop opened it: a private view of the same stick
    mount --bind "$umnt" "$mnt" 2>/dev/null && mount -o remount,bind,nosuid,nodev,noexec "$mnt" 2>/dev/null || mnt_failed=1
  else
    mount -o ro,nosuid,nodev,noexec "/dev/$dev" "$mnt" 2>/dev/null || mnt_failed=1
    rw=1; LAST_WORDS=" You can unplug the stick now."
  fi
  if [ "$mnt_failed" = 1 ] || [ "$(findmnt -n -o SOURCE -M "$mnt" 2>/dev/null | head -1)" != "/dev/$dev" ]; then
    drop_mount "$mnt"; log "couldn't open the stick"
    notify "Unbrick couldn't open the stick. Unplug it and plug it in again."; exit 0; fi
  trap 'cleanup_stage; drop_mount "$mnt"; exit 0' TERM INT HUP
  if [ $rw = 1 ]; then process_stick "$mnt" mount -o remount,rw,nosuid,nodev,noexec "$mnt"
  else process_stick "$mnt"; fi
  sync; drop_mount "$mnt"
  exit 0
}

run_mac() {
  [ -f "$TRUSTED" ] || exit 0
  trim_log
  for d in "$VAR"/stage.*; do CUR_STAGE="$d"; cleanup_stage; done
  trap 'cleanup_stage; exit 0' TERM INT HUP
  local handled="" keep v info name dev mounted
  while :; do
    for v in /Volumes/*; do
      [ -f "$v/System files/MANIFEST.sha256" ] && v="$v/System files"
      [ -d "$v" ] && [ ! -L "$v" ] && [ -f "$v/MANIFEST.sha256" ] || continue
      dev=$(df -P "$v" 2>/dev/null | awk 'NR == 2 { print $1 }')      # done already: don't ask about it again every five seconds
      [ -n "$dev" ] && case "$NL$handled" in *"$NL$dev$NL"*) continue;; esac
      info=$(diskutil info "$(mount_of "$v")" 2>/dev/null) || continue
      name=$(printf '%s\n' "$info" | sed -n 's/^ *Volume Name: *//p' | head -1)
      [ "$(lower "$name")" = "$LABEL" ] || continue
      dev=$(printf '%s\n' "$info" | sed -n 's/^ *Device Node: *//p' | head -1)
      [ -n "$dev" ] || continue
      case "$NL$handled" in *"$NL$dev$NL"*) continue;; esac
      handled="$handled$dev$NL"
      log "stick plugged in (${dev#/dev/})"
      process_stick "$v"
    done
    keep=""; mounted=$(mount | awk '{print $1}')   # forget sticks that were unplugged, so the next plug-in runs again
    for dev in $handled; do printf '%s\n' "$mounted" | grep -qx "$dev" && keep="$keep$dev$NL"; done
    handled="$keep"
    [ -z "$handled" ] && exit 0
    sleep 5
  done
}

# ---------- install / uninstall / status ----------
need_root() {
  [ "$(id -u)" = 0 ] && return 0
  command -v sudo >/dev/null 2>&1 || { say "This needs an administrator. Run it again with sudo."; exit 1; }
  if ! sudo -n true >/dev/null 2>&1; then   # sudo's own error text is never shown
    [ -t 0 ] || { say "This needs an administrator. Run it again with sudo, or turn it on from the Unbrick app."; exit 1; }
    sudo -v 2>/dev/null || { say "Nothing changed: the administrator password wasn't accepted."; exit 1; }
  fi
  exec sudo bash "$SELF" "$@"
}
stick_label() {
  if [ "$OS" = Darwin ]; then diskutil info "$(mount_of "$1")" 2>/dev/null | sed -n 's/^ *Volume Name: *//p' | head -1
  else local s; s=$(findmnt -n -o SOURCE -T "$1" 2>/dev/null | head -1); [ -b "$s" ] && blkid -o value -s LABEL "$s" 2>/dev/null; fi
}
repair_running() {
  if [ "$OS" = Darwin ]; then ls -d "$VAR"/stage.* >/dev/null 2>&1 && launchctl print "system/$JOB" 2>/dev/null | grep -q "state = running"   # a folder alone may be left from a power cut
  else systemctl list-units --no-legend --state=activating 'unbrick-autostart@*' 2>/dev/null | grep -q .; fi
}

do_install() {
  local yes="$1" differ="" stick tmp n=0 bad=0 rel h m a
  stick=$(cd "$(dirname "$SELF")/.." 2>/dev/null && pwd -P)
  if [ -z "$stick" ] || [ ! -f "$stick/MANIFEST.sha256" ] || [ ! -f "$stick/$SCAN" ]; then
    say "Run this from the Unbrick stick (its ScanAndFix folder), and make sure the stick has MANIFEST.sha256 at its top."; exit 1; fi
  if [ "$OS" = Linux ]; then
    { [ -d /run/systemd/system ] && command -v udevadm >/dev/null 2>&1 && command -v flock >/dev/null 2>&1; } ||
      { say "Auto-start needs systemd and udev, which this computer doesn't use. Start Unbrick by hand instead."; exit 1; }
  fi
  if [ "$yes" != 1 ]; then
    say "Auto-start: whenever this Unbrick stick is plugged into this computer, it checks the computer and"
    say "applies the safe repairs by itself, with no clicks. Anything risky is still left for a person."
  fi
  if [ "$yes" != 1 ]; then
    [ -t 0 ] || { say "Add --yes to turn auto-start on without the question."; exit 1; }
    printf 'Turn on auto-start? [y/N] '; read -r a
    case "$a" in [yY]*) ;; *) say "Nothing changed."; exit 0;; esac
  fi
  if [ "$(lower "$(stick_label "$stick")")" != "$LABEL" ]; then   # it could never start, so don't pretend to set it up
    say "Auto-start wasn't turned on. This stick has to be named Unbrick first: rename it (on a Mac, click its name in Finder and press Return), then try again."; exit 1; fi
  if ! fs_ok "$stick"; then
    say "Auto-start wasn't turned on. It only works from a stick formatted as FAT32 or exFAT, and this one isn't: make a fresh Unbrick stick, then try again."; exit 1; fi
  say "Checking this stick's files. This can take a minute."
  tmp=$(mktemp -d) || { say "Couldn't make a temporary folder. Free some disk space and try again."; exit 1; }
  normalize_manifest "$stick/MANIFEST.sha256" > "$tmp/manifest"
  list_scope "$stick" > "$tmp/files"
  : > "$tmp/trusted"
  sums_of "$stick" < "$tmp/files" > "$tmp/sums"
  while IFS= read -r rel; do
    safe_rel "$rel" && [ -f "$stick/$rel" ] || continue
    h=$(F="$rel" awk 'substr($0, 67) == ENVIRON["F"] { print substr($0, 1, 64); exit }' "$tmp/sums")
    [ -n "$h" ] || h=$(sha_of "$stick/$rel")       # an odd name
    [ ${#h} = 64 ] || { bad=$((bad+1)); continue; }
    m=$(manifest_hash "$tmp/manifest" "$rel")
    [ -n "$m" ] && [ "$m" != "$h" ] && { bad=$((bad+1)); [ $bad -le 3 ] && differ="$differ${differ:+, }${rel##*/}"; }
    printf '%s  %s\n' "$h" "$rel" >> "$tmp/trusted"; n=$((n+1))
  done < "$tmp/files"
  if [ $bad -gt 0 ]; then rm -rf "$tmp"
    say "Auto-start wasn't turned on. $bad of this stick's files aren't the ones it was built with${differ:+ ($differ)}, usually from an update that didn't finish. In Unbrick, open Settings > Check the stick > Update, then try again."; exit 1; fi
  if ! grep -q "  $SCAN\$" "$tmp/trusted"; then rm -rf "$tmp"; say "The repair script is missing from this stick. Re-copy the stick, then try again."; exit 1; fi

  mkdir -p "$CONF" "$VAR" "$(dirname "$BIN")" || { rm -rf "$tmp"; say "Couldn't write to the system folders. Check the disk isn't full, then try again."; exit 1; }
  chown root "$CONF" "$VAR" "$(dirname "$BIN")"; chmod 755 "$CONF" "$(dirname "$BIN")"; chmod 700 "$VAR"
  cat "$tmp/trusted" > "$TRUSTED" && cat "$stick/MANIFEST.sha256" > "$CONF/manifest.sha256" &&
    printf 'Set up: %s\nTrusted files: %s\n' "$(date '+%Y-%m-%d %H:%M')" "$n" > "$CONF/installed.txt" &&
    cat "$SELF" > "$BIN" || { rm -rf "$tmp"; say "Couldn't save auto-start's files. Check the disk isn't full, then try again."; exit 1; }
  rm -rf "$tmp"
  chmod 644 "$TRUSTED" "$CONF/manifest.sha256" "$CONF/installed.txt"; chmod 755 "$BIN"; chown root "$TRUSTED" "$BIN"
  touch "$LOG"; chmod 644 "$LOG"

  if [ "$OS" = Linux ]; then
    cat > "$RULE" <<'EOF'
# Unbrick auto-start: a stick named Unbrick was plugged in -> check it and start the repair (see unbrick-autostart@.service)
ACTION!="remove", SUBSYSTEM=="block", ENV{ID_FS_USAGE}=="filesystem", ENV{ID_FS_LABEL}=="[Uu][Nn][Bb][Rr][Ii][Cc][Kk]", TAG+="systemd", ENV{SYSTEMD_WANTS}+="unbrick-autostart@%k.service"
EOF
    cat > "$UNIT" <<EOF
[Unit]
Description=Unbrick auto-start repair (%I)
BindsTo=dev-%i.device
After=dev-%i.device

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/bin/bash $BIN run %i
TimeoutStartSec=5h
EOF
    chmod 644 "$RULE" "$UNIT"
    udevadm control --reload-rules >/dev/null 2>&1; systemctl daemon-reload >/dev/null 2>&1
  else
    cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$JOB</string>
  <key>ProgramArguments</key>
  <array><string>/bin/bash</string><string>$BIN</string><string>run</string></array>
  <key>StartOnMount</key><true/>
  <key>RunAtLoad</key><false/>
  <key>StandardOutPath</key><string>/dev/null</string>
  <key>StandardErrorPath</key><string>/dev/null</string>
</dict>
</plist>
EOF
    chown root:wheel "$PLIST"; chmod 644 "$PLIST"
    launchctl bootout "system/$JOB" >/dev/null 2>&1
    launchctl bootstrap system "$PLIST" >/dev/null 2>&1 || { say "Auto-start's files are saved but macOS didn't start it. Restart the Mac to finish."; exit 1; }
  fi
  log "auto-start turned on ($n trusted files)"
  say "Auto-start is on. Unplug the stick; next time it's plugged in, the repair starts by itself."
  say "To turn it off: sudo bash \"$stick/ScanAndFix/autostart-install.sh\" uninstall"
}

do_uninstall() {
  if repair_running; then say "A repair is running right now. Wait until it finishes, then try again."; exit 1; fi
  if [ "$OS" = Linux ]; then
    systemctl stop 'unbrick-autostart@*' >/dev/null 2>&1
    rm -f "$RULE" "$UNIT"
    udevadm control --reload-rules >/dev/null 2>&1; systemctl daemon-reload >/dev/null 2>&1
    rm -rf "$(dirname "$BIN")"
  else
    launchctl bootout "system/$JOB" >/dev/null 2>&1; rm -f "$PLIST"
  fi
  for d in "$VAR"/stage.*; do CUR_STAGE="$d"; cleanup_stage; done
  rm -rf "$CONF" "$VAR"
  log "auto-start turned off"
  say "Auto-start is off. Plugging in the stick no longer starts anything. (The log stays at $LOG.)"
}

do_status() {
  local on=1
  [ -f "$TRUSTED" ] && [ -f "$BIN" ] || on=0
  if [ "$OS" = Linux ]; then [ -f "$RULE" ] && [ -f "$UNIT" ] || on=0
  else [ -f "$PLIST" ] || on=0; fi
  if [ $on = 1 ]; then say "Auto-start is ON."; sed 's/^/  /' "$CONF/installed.txt" 2>/dev/null
  elif [ -f "$TRUSTED" ] || [ -f "$BIN" ]; then say "Auto-start is only partly set up. Run install again, or uninstall."
  else say "Auto-start is OFF."; fi
  if [ -s "$LOG" ]; then say "Last events:"; tail -n 6 "$LOG" 2>/dev/null | sed 's/^/  /'; fi
}

main() {
  local cmd="${1:-}" yes=0 a
  for a in "$@"; do case "$a" in --yes|-y) yes=1;; esac; done
  case "$cmd" in
    install)   need_root "$@"; exec 2>/dev/null; do_install "$yes";;
    uninstall) need_root "$@"; exec 2>/dev/null; do_uninstall;;
    status)    exec 2>/dev/null; do_status;;
    run)       [ "$(id -u)" = 0 ] || { say "This part only runs when a stick is plugged in."; exit 1; }
               exec 2>/dev/null; RUNNING=1
               if [ "$OS" = Linux ]; then run_linux "${2:-}"; else run_mac; fi;;
    *) say "Usage: sudo bash autostart-install.sh install | uninstall | status"; exit 1;;
  esac
}
main "$@"
