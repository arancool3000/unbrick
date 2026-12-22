#!/bin/bash
# Unbrick Guardian for Mac and Linux: protection that STAYS on the computer after the stick is removed.
#   sudo bash guardian-unix.sh install     copy the protection onto this computer and start it
#   sudo bash guardian-unix.sh uninstall   remove all of it (anything it caught is saved first)
#        bash guardian-unix.sh status      is it running, are the reference files intact, any alerts?
#   An optional second argument names the stick folder (default: the folder above this script).
# What it installs:
#   Linux: /opt/unbrick + a systemd service (unbrick-guardian) running live.py: system files put back,
#          new files virus-scanned, ransomware frozen and its keys caught, crashed services restarted.
#   Mac:   /Library/Application Support/Unbrick + a launchd daemon (com.unbrick.guardian) running
#          tripwire-mac.py: if a reference file changes, the program doing it is frozen, Wi-Fi goes off,
#          evidence is saved and you get a notification.
# Both copy live.py, memcatch.py, unlock.py, canary.py, quarantine.sh and the portable virus scanner
# with its definitions, and place reference files (canary.py) in each user's Documents, Desktop, Pictures.
# Safe to run again: it updates in place. Files that were already there are backed up and put back on
# uninstall. Works with macOS bash 3.2.

ACTION=$(printf '%s' "${1:-}" | tr '[:upper:]' '[:lower:]' | tr -d '[:space:]')
HERE=$(cd "$(dirname "$0")" 2>/dev/null && pwd)
STICK=${2:-$(dirname "${HERE:-.}")}
OSNAME=$(uname -s 2>/dev/null)
FILES="live.py memcatch.py unlock.py canary.py quarantine.sh"
case "$OSNAME" in
  Darwin) KIND=mac;   DEST="/Library/Application Support/Unbrick"; FILES="$FILES tripwire-mac.py"
          LABEL=com.unbrick.guardian; PLIST=/Library/LaunchDaemons/com.unbrick.guardian.plist ;;
  Linux)  KIND=linux; DEST=/opt/unbrick; UNIT=unbrick-guardian.service; UNITFILE=/etc/systemd/system/unbrick-guardian.service ;;
  *)      echo "Guardian works on Mac and Linux. On Windows, use guardian.ps1 instead."; exit 1 ;;
esac
# for testing only: install somewhere else (the service name stays the same)
[ -n "${UNBRICK_GUARDIAN_DEST:-}" ] && case "$UNBRICK_GUARDIAN_DEST" in /?*) DEST=${UNBRICK_GUARDIAN_DEST%/} ;; esac
MARK="$DEST/.guardian"          # what Guardian created, and backups of anything it replaced
LOG=""
PY=""

# Raw errors never reach the screen: they go to a file that's kept with the reports if anything failed.
ERRLOG=$(mktemp "${TMPDIR:-/tmp}/unbrick-guardian.XXXXXX" 2>/dev/null) || ERRLOG=/dev/null
exec 2>>"$ERRLOG"
finish() {
  if [ "$ERRLOG" != /dev/null ]; then
    if [ -s "$ERRLOG" ] && [ -d "$DEST/Reports" ]; then cat "$ERRLOG" >> "$DEST/Reports/guardian-errors.txt"; fi
    rm -f "$ERRLOG"
  fi
}
trap finish EXIT
trap 'echo; echo "Stopped before it finished. Run the same command again to complete it."; exit 130' INT TERM

say()  { echo "$*"; [ -n "$LOG" ] && echo "$*" >> "$LOG"; }
warn() { say "  WARNING: $*"; }
q()    { "$@" >/dev/null 2>&1; }
usage() {
  echo "Usage: sudo bash guardian-unix.sh install | uninstall | status"
  echo "  install    keep Unbrick's protection on this computer after the stick is removed"
  echo "  uninstall  remove it again"
  echo "  status     show whether it's running"
}
need_root() {
  [ "$(id -u)" = 0 ] && return 0
  echo "This needs administrator rights. Run it again with sudo in front: sudo bash \"$0\" $ACTION"
  exit 1
}
same_dir() { [ -d "$1" ] && [ -d "$2" ] && [ "$(cd "$1" && pwd -P)" = "$(cd "$2" && pwd -P)" ]; }
find_stick() {   # a plugged-in Unbrick stick (not the installed copy)
  local d
  for d in /Volumes/* /media/* /media/*/* /run/media/*/* /mnt/*; do
    [ -d "$d/System files/ScanAndFix" ] && d="$d/System files"       # the beginner layout keeps everything in there
    [ -f "$d/ScanAndFix/canary.py" ] && [ -d "$d/Quarantine" ] && ! same_dir "$d" "$DEST" && { echo "$d"; return 0; }
  done
  return 1
}
# Unbrick server mode (servermode.sh) runs Unbrick Live from the same folder: share it, don't break it
server_mode() { [ "$KIND" = linux ] && grep -qF "$DEST/ScanAndFix/live.py" /etc/systemd/system/unbrick-live.service 2>/dev/null; }
py_ok() { "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 6) else 1)' >/dev/null 2>&1; }
pick_python() {
  local p
  if [ "$KIND" = mac ]; then
    # /usr/bin/python3 is only a stub that pops up an installer unless the command line tools are there
    if xcode-select -p >/dev/null 2>&1 && py_ok /usr/bin/python3; then PY=/usr/bin/python3; return 0; fi
    for p in /opt/homebrew/bin/python3 /usr/local/bin/python3 /Library/Frameworks/Python.framework/Versions/Current/bin/python3; do
      if [ -x "$p" ] && py_ok "$p"; then PY=$p; return 0; fi
    done
    return 1
  fi
  for p in /usr/bin/python3 "$(command -v python3 2>/dev/null)"; do
    if [ -n "$p" ] && [ -x "$p" ] && py_ok "$p"; then PY=$p; return 0; fi
  done
  return 1
}

# ---------- copying, with a record of what's ours ----------
created()  { grep -qxF "$1" "$MARK/created" 2>/dev/null; }
put_file() {   # put_file <source> <path inside DEST>
  local src=$1 rel=$2 dst="$DEST/$2"
  if [ -e "$dst" ] && ! created "$rel"; then
    if [ ! -e "$MARK/backup/$rel" ]; then
      mkdir -p "$(dirname "$MARK/backup/$rel")" && cp -p "$dst" "$MARK/backup/$rel" || return 1
    fi
  fi
  [ -e "$dst" ] || created "$rel" || echo "$rel" >> "$MARK/created"
  cp "$src" "$dst.new.$$" && mv -f "$dst.new.$$" "$dst" || { rm -f "$dst.new.$$"; return 1; }
  return 0
}
put_dir() {    # put_dir <source folder> <path inside DEST>
  local src=$1 rel=$2 dst="$DEST/$2"
  [ -d "$dst" ] || created "$rel" || echo "$rel" >> "$MARK/created"
  mkdir -p "$dst" && cp -R "$src/." "$dst/"
}
kb_free() { local d=$1; while [ ! -d "$d" ]; do d=$(dirname "$d"); done; df -Pk "$d" 2>/dev/null | awk 'NR==2 {print $4}'; }
kb_used() { du -sk "$@" 2>/dev/null | awk '{s+=$1} END {print s+0}'; }

# Reference-file helper, using the installed canary.py's own list of files:
#   refs count   -> "<intact> <changed> <unreadable> 0"
#   refs list    -> the reference files that exist now, one per line
#   refs missing -> how many canary.py would create now
#   refs remove  -> removes the files named on stdin, only if unchanged -> "<intact> <changed> <unreadable> <removed>"
refs() {
  local code
  code=$(cat <<'PYEOF'
import os, sys, hashlib, platform
dest, act = sys.argv[1], sys.argv[2]
sys.path.insert(0, os.path.join(dest, "ScanAndFix"))
import canary
def sha(p):
    with open(p, "rb") as f: return hashlib.sha256(f.read()).hexdigest()
vault = os.path.join(dest, "Vault", platform.node().split(".")[0] or "computer")
names = {name: maker for name, maker in canary.FILES.values()}
if act == "remove":
    paths = [l.rstrip("\n") for l in sys.stdin if l.strip()]
    paths = [p for p in paths if os.path.basename(p) in names]
else:
    try: homes = canary.homes()
    except Exception: homes = []
    paths = [os.path.join(h, folder, name) for h in homes for folder, (name, _) in canary.FILES.items()]
ok = changed = unreadable = removed = 0
if act == "missing":    # how many canary.py would create now (folder there, file and locked copy not)
    print(sum(1 for p in paths if os.path.isdir(os.path.dirname(p)) and not os.path.exists(p)
              and not any(os.path.exists(p + e) for e in (".locked", ".encrypted", ".enc"))))
    sys.exit(0)
for p in paths:
    if not os.path.exists(p): continue
    if act == "list": print(p); continue
    name = os.path.basename(p)
    try: want = sha(os.path.join(vault, name))
    except OSError: want = hashlib.sha256(names[name](name)).hexdigest()
    try: same = sha(p) == want
    except OSError: unreadable += 1; continue
    if not same: changed += 1; continue
    ok += 1
    if act == "remove":
        try: os.remove(p); removed += 1
        except OSError: pass
if act != "list": print(ok, changed, unreadable, removed)
PYEOF
)
  if [ "$1" = list ] || [ "$1" = missing ]; then "$PY" -B -c "$code" "$DEST" "$1" 2>/dev/null; return 0; fi
  "$PY" -B -c "$code" "$DEST" "$1" 2>/dev/null || echo "? ? ? ?"
}

# =====================================================================================================
do_install() {
  need_root
  local m=5 f missing="" a src need have sv=0 out n
  say "[1/$m] Checking this computer"
  if [ ! -d "$STICK/ScanAndFix" ] || same_dir "$STICK" "$DEST"; then
    STICK=$(find_stick)
    if [ -z "$STICK" ]; then say "  The Unbrick stick wasn't found. Plug it in and run ScanAndFix/guardian-unix.sh from it."; exit 1; fi
  fi
  for f in $FILES; do [ -f "$STICK/ScanAndFix/$f" ] || missing="$missing $f"; done
  if [ -n "$missing" ]; then
    say "  The stick is missing:$missing. Copy a complete Unbrick onto it, then try again."; exit 1
  fi
  if ! pick_python; then
    if [ "$KIND" = mac ]; then
      say "  Python 3 is needed and isn't installed. Run: xcode-select --install  (Apple's free command line tools), then try again."
    else
      say "  Python 3 is needed and isn't installed. Install it (for example: sudo apt install python3), then try again."
    fi
    exit 1
  fi
  if [ "$KIND" = linux ] && ! [ -d /run/systemd/system ]; then
    say "  This Linux doesn't use systemd, so protection can't start by itself at boot. Nothing was changed."; exit 1
  fi
  if [ "$KIND" = mac ] && ! command -v launchctl >/dev/null 2>&1; then
    say "  launchctl is missing, so protection can't start by itself. Nothing was changed."; exit 1
  fi
  if [ "$(kb_free "$DEST")" -lt 51200 ] 2>/dev/null; then
    say "  Less than 50 MB free on this computer's disk. Free some space, then try again. Nothing was changed."; exit 1
  fi
  say "  OK: $( [ "$KIND" = mac ] && echo "Mac, launchd" || echo "Linux, systemd"), Python 3 found"

  say "[2/$m] Copying the protection to $DEST"
  # stop our own copy first so files aren't replaced under a running watcher
  if [ "$KIND" = linux ]; then q systemctl stop "$UNIT"
  else q launchctl bootout "system/$LABEL" || q launchctl unload "$PLIST"; fi
  if [ ! -d "$DEST" ]; then mkdir -p "$DEST" || { say "  Couldn't create $DEST (disk read-only?). Nothing was changed."; exit 1; }; sv=1; fi
  mkdir -p "$MARK/backup" || { say "  Couldn't write to $DEST (disk full or read-only?). Nothing was changed."; exit 1; }
  for f in ScanAndFix Tools Quarantine Reports Vault; do
    [ -d "$DEST/$f" ] && continue
    mkdir -p "$DEST/$f" || { say "  Couldn't write to $DEST (disk full or read-only?)."; exit 1; }
    grep -qxF "$f" "$MARK/dirs-created" 2>/dev/null || echo "$f" >> "$MARK/dirs-created"
  done
  [ "$sv" = 1 ] && [ ! -f "$MARK/dest-created" ] && touch "$MARK/dest-created"
  touch "$MARK/created"
  chmod 700 "$DEST/Quarantine" "$MARK"
  LOG="$DEST/Reports/guardian.txt"; echo "--- install $(date '+%Y-%m-%d %H:%M')" >> "$LOG"
  for f in $FILES; do
    if put_file "$STICK/ScanAndFix/$f" "ScanAndFix/$f"; then chmod 755 "$DEST/ScanAndFix/$f"
    else say "  Couldn't copy $f (disk full?). Run install again once there's space."; exit 1; fi
  done
  say "  programs copied: $(echo $FILES | sed 's/ /, /g')"
  if [ "$KIND" = mac ]; then src="$STICK/Tools/Mac/clamav"; a="Tools/Mac/clamav"
  else a="Tools/Linux/clamav-$(uname -m)"; src="$STICK/$a"; fi
  need=$(kb_used "$src" "$STICK/Tools/clamav-db"); have=$(kb_free "$DEST")
  if [ ! -x "$src/bin/clamscan" ]; then
    warn "this stick has no portable virus scanner for this computer, so new files won't be virus-scanned (an installed ClamAV is used if there is one)"
  elif [ "${need:-0}" -gt $(( ${have:-0} - 307200 )) ]; then
    warn "not enough free space for the virus scanner ($(( need / 1024 )) MB); protection runs without it"
  else
    if put_dir "$src" "$a"; then say "  virus scanner copied"; else warn "the virus scanner couldn't be copied (disk full?)"; fi
    if [ -d "$STICK/Tools/clamav-db" ]; then
      if put_dir "$STICK/Tools/clamav-db" "Tools/clamav-db"; then say "  virus definitions copied"
      else warn "the virus definitions couldn't be copied"; fi
    else warn "no virus definitions on the stick yet (run Prepare on the stick to download them)"; fi
  fi
  if [ "$KIND" = linux ] && ! command -v inotifywait >/dev/null 2>&1; then
    say "  installing inotify-tools (needed to watch files)"
    if command -v apt-get >/dev/null 2>&1; then DEBIAN_FRONTEND=noninteractive q timeout 900 apt-get install -y -qq inotify-tools
    elif command -v dnf >/dev/null 2>&1; then q timeout 900 dnf install -y -q inotify-tools
    elif command -v pacman >/dev/null 2>&1; then q timeout 900 pacman -S --noconfirm --needed inotify-tools
    elif command -v zypper >/dev/null 2>&1; then q timeout 900 zypper -n install inotify-tools; fi
    if command -v inotifywait >/dev/null 2>&1; then touch "$MARK/inotify-ours"
    else warn "inotify-tools couldn't be installed (no internet?). Protection starts once it's installed."; fi
  fi
  chown -R 0:0 "$DEST/ScanAndFix" "$DEST/Tools" "$MARK" 2>/dev/null

  say "[3/$m] Reference files (ransomware tripwire)"
  local paused=""
  if [ "$KIND" = linux ] && [ "$(refs missing)" != 0 ] && systemctl is-active -q unbrick-live.service 2>/dev/null; then
    # Unbrick Live (server mode) would treat new reference files as an attack: pause it for a moment
    q systemctl stop unbrick-live.service && paused=1
  fi
  refs list > "$MARK/refs-before"
  out=$("$PY" -B "$DEST/ScanAndFix/canary.py" "$DEST" 2>>"$ERRLOG")
  # remember which reference files Guardian placed, so uninstall removes those and nothing else
  refs list | grep -vxF -f "$MARK/refs-before" >> "$MARK/refs-created"
  sort -u "$MARK/refs-created" -o "$MARK/refs-created"; rm -f "$MARK/refs-before"
  if [ -n "$out" ]; then echo "$out" | sed -e 's/^ *//' -e 's/^/  /' | sed -E 's#/(Users|home)/[^/]+/#~/#g' | while IFS= read -r l; do say "$l"; done
  else warn "the reference files couldn't be placed (folders not readable?)"; fi
  # the stick keeps its own originals too (same content), so it can unlock files even if this disk is lost
  q "$PY" -B "$STICK/ScanAndFix/canary.py" "$STICK"
  if [ -n "$paused" ]; then sleep 2; q systemctl start unbrick-live.service; say "  Unbrick Live (server mode) restarted"; fi

  say "[4/$m] Starting it, now and at every start-up"
  if [ "$KIND" = linux ]; then install_systemd; else install_launchd; fi

  say "[5/$m] Checking it runs"
  sleep 4
  if [ "$KIND" = linux ]; then
    if systemctl is-active -q "$UNIT"; then say "  FIXED Guardian is running and starts by itself after every restart"
    elif systemctl is-active -q unbrick-live.service; then
      say "  Unbrick Live (server mode) is already watching this computer, so Guardian's copy waits and takes over if server mode is switched off (after a restart)"
    else warn "Guardian didn't start yet; it keeps retrying. Run: sudo bash \"$0\" status"; fi
  else
    for n in 1 2 3 4 5 6 7 8; do [ -s "$DEST/Reports/tripwire-status.txt" ] && break; sleep 1; done
    if mac_running; then say "  FIXED Guardian is running and starts by itself after every restart"
    else warn "Guardian didn't start yet; launchd keeps retrying. Run: sudo bash \"$0\" status"; fi
    if grep -q "unreadable" "$DEST/Reports/tripwire-status.txt" 2>/dev/null; then
      warn "macOS keeps your Documents, Desktop and Pictures private, so Guardian can't watch all of them. Nothing for you to do: don't give python3 Full Disk Access, as every script on this Mac would get it"
    fi
  fi
  say ""
  say "Guardian is installed in $DEST. You can remove the stick."
  say "To remove it later: sudo bash \"$DEST/ScanAndFix/guardian-unix.sh\" uninstall"
  put_file "$STICK/ScanAndFix/guardian-unix.sh" "ScanAndFix/guardian-unix.sh" && chmod 755 "$DEST/ScanAndFix/guardian-unix.sh"
  return 0
}

install_systemd() {
  local ver cond="" errs=0
  ver=$(systemctl --version 2>/dev/null | awk 'NR==1 {print $2}' | tr -cd '0-9')
  # don't run a second watcher next to Unbrick Live (server mode); needs systemd 243 or newer
  if [ "${ver:-0}" -ge 243 ]; then cond="ExecCondition=/bin/sh -c '! systemctl is-active --quiet unbrick-live.service'"; fi
  {
    echo "[Unit]"
    echo "Description=Unbrick Guardian: protection that stays after the stick is removed"
    echo "After=network.target unbrick-live.service"
    echo "[Service]"
    [ -n "$cond" ] && echo "$cond"
    echo "ExecStart=$PY -u -B $DEST/ScanAndFix/live.py $DEST"
    echo "Restart=on-failure"
    echo "RestartSec=15"
    echo "Nice=5"
    if [ "${ver:-0}" -ge 240 ]; then
      echo "StandardOutput=append:$DEST/Reports/guardian-live.log"
      echo "StandardError=append:$DEST/Reports/guardian-errors.txt"
    fi
    echo "[Install]"
    echo "WantedBy=multi-user.target"
  } > "$UNITFILE.new" && mv -f "$UNITFILE.new" "$UNITFILE" || { warn "the service file couldn't be written"; return 1; }
  chmod 644 "$UNITFILE"
  q systemctl daemon-reload || errs=1
  q systemctl enable "$UNIT" || errs=1
  q systemctl restart "$UNIT"
  [ "$errs" = 0 ] && say "  service unbrick-guardian set up" || warn "systemd didn't accept the service; run status for details"
}

mac_running() {
  launchctl print "system/$LABEL" 2>/dev/null | grep -q "state = running" && return 0
  pgrep -f "tripwire-mac.py" >/dev/null 2>&1
}
install_launchd() {
  local x_dest x_py
  x_dest=$(printf '%s' "$DEST" | sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g')
  x_py=$(printf '%s' "$PY" | sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g')
  cat > "$PLIST.new" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$x_py</string>
    <string>-u</string>
    <string>-B</string>
    <string>$x_dest/ScanAndFix/tripwire-mac.py</string>
    <string>$x_dest</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>StandardOutPath</key><string>$x_dest/Reports/tripwire.log</string>
  <key>StandardErrorPath</key><string>$x_dest/Reports/guardian-errors.txt</string>
</dict>
</plist>
EOF
  if [ ! -s "$PLIST.new" ] || ! q plutil -lint "$PLIST.new"; then rm -f "$PLIST.new"; warn "the start-up file couldn't be written"; return 1; fi
  mv -f "$PLIST.new" "$PLIST" && chown 0:0 "$PLIST" && chmod 644 "$PLIST"
  rm -f "$DEST/Reports/tripwire-status.txt"
  if q launchctl bootstrap system "$PLIST" || q launchctl load -w "$PLIST"; then say "  background tripwire set up (checks every 5 seconds)"
  else warn "launchd didn't accept the tripwire; a restart usually fixes this"; fi
}

# =====================================================================================================
do_uninstall() {
  need_root
  local m=4 r stamp saved="" kept="" rel n
  if [ ! -d "$MARK" ] && [ ! -f "${UNITFILE:-$PLIST}" ]; then
    if ! server_mode && { [ -n "$(ls -A "$DEST/Quarantine" 2>/dev/null)" ] || [ -s "$DEST/Reports/alerts.log" ]; }; then
      move_leftovers; return 0
    fi
    say "Guardian isn't installed on this computer. Nothing to remove."; return 0
  fi
  [ -d "$DEST/Reports" ] && LOG="$DEST/Reports/guardian.txt" && echo "--- uninstall $(date '+%Y-%m-%d %H:%M')" >> "$LOG"
  stamp=$(date +%Y%m%d-%H%M%S)

  say "[1/$m] Stopping the background protection"
  if [ "$KIND" = linux ]; then
    q systemctl disable --now "$UNIT"; rm -f "$UNITFILE"; q systemctl daemon-reload; q systemctl reset-failed "$UNIT"
  else
    q launchctl bootout "system/$LABEL" || q launchctl unload -w "$PLIST"; rm -f "$PLIST"
  fi
  n=0; while [ "$KIND" = mac ] && mac_running && [ $n -lt 5 ]; do sleep 1; n=$((n + 1)); done
  if [ $n -ge 5 ]; then say "  removed from start-up, but it's still running until you restart the Mac"
  else say "  stopped and removed from start-up"; fi

  say "[2/$m] Reference files"
  if server_mode; then say "  kept: Unbrick Live (server mode) still uses them"
  elif [ ! -s "$MARK/refs-created" ]; then say "  none were placed by Guardian (any that were already there stay)"
  elif pick_python && [ -f "$DEST/ScanAndFix/canary.py" ]; then
    set -- $(refs remove < "$MARK/refs-created")
    if [ "$1" = "?" ]; then say "  left in place (couldn't check them)"
    else
      say "  removed $4 unchanged reference file(s)"
      [ "${3:-0}" -gt 0 ] && say "  $3 couldn't be read and were left in place"
      [ "${2:-0}" -gt 0 ] && warn "$2 reference file(s) were changed by something and were left in place (worth a virus scan)"
    fi
  else say "  left in place (couldn't check them)"; fi

  say "[3/$m] Saving anything Guardian caught"
  if server_mode; then say "  kept in $DEST: Unbrick Live (server mode) still uses those folders"
  elif [ -n "$(ls -A "$DEST/Quarantine" 2>/dev/null)" ] || [ -s "$DEST/Reports/alerts.log" ]; then
    if [ ! -d "$STICK/Quarantine" ] || same_dir "$STICK" "$DEST"; then STICK=$(find_stick); fi
    r="$STICK/Quarantine/guardian-saved-$stamp"
    if [ -n "$STICK" ] && [ -d "$STICK/Quarantine" ] && mkdir -p "$r/Quarantine" "$r/Reports" \
       && cp -R "$DEST/Quarantine/." "$r/Quarantine/" && cp -R "$DEST/Reports/." "$r/Reports/"; then
      say "  FIXED what it caught, and its reports, copied to the stick (Quarantine/guardian-saved-$stamp)"
    else
      kept=1; say "  no stick to copy them to, so they stay in $DEST (plug in the stick and run uninstall from it again to move them)"
    fi
  else say "  nothing was caught"; fi

  say "[4/$m] Removing the program files"
  # put back anything that was there before Guardian (for example server mode's copies)
  if [ -d "$MARK/backup" ]; then
    (cd "$MARK/backup" && find . -type f) 2>/dev/null | while IFS= read -r rel; do
      rel=${rel#./}; mkdir -p "$(dirname "$DEST/$rel")" && cp -p "$MARK/backup/$rel" "$DEST/$rel"
    done
  fi
  if server_mode; then
    say "  Unbrick Live (server mode) runs from $DEST too: its files were put back as they were"
    LOG=""
    rm -f "$DEST/ScanAndFix/guardian-unix.sh" "$DEST/ScanAndFix/tripwire-mac.py" "$DEST/Reports/guardian.txt" "$DEST/Reports/guardian-errors.txt"
    grep -q " ALERT " "$DEST/Reports/guardian-live.log" 2>/dev/null || rm -f "$DEST/Reports/guardian-live.log"
    # folders Guardian made: its Vault copy goes (originals can always be made again); others only if empty
    [ -f "$MARK/dirs-created" ] && while IFS= read -r rel; do
      case "$rel" in
        Vault) rm -rf "$DEST/Vault" ;;
        ""|/*|*..*) ;;
        *) rmdir "$DEST/$rel" >/dev/null 2>&1 ;;
      esac
    done < "$MARK/dirs-created"
    rm -rf "$MARK"
  else
    if [ -f "$MARK/created" ]; then
      while IFS= read -r rel; do
        case "$rel" in ""|/*|*..*) continue ;; esac
        [ -e "$DEST/$rel" ] && rm -rf "$DEST/$rel"
      done < "$MARK/created"
    fi
    rm -rf "$DEST/ScanAndFix/guardian-unix.sh" "$DEST/ScanAndFix/__pycache__"
    if [ -f "$MARK/inotify-ours" ] && command -v apt-get >/dev/null 2>&1; then
      DEBIAN_FRONTEND=noninteractive q timeout 600 apt-get remove -y -qq inotify-tools
    fi
    rm -rf "$MARK"
    # data folders: the Vault originals can always be made again (the stick keeps its own); what was
    # caught goes only once it's safely on the stick
    rm -rf "$DEST/Vault"
    [ -z "$kept" ] && rm -rf "$DEST/Quarantine" "$DEST/Reports"
    for d in ScanAndFix Tools/Linux Tools/Mac Tools ""; do rmdir "$DEST/$d" >/dev/null 2>&1; done
    say "  removed"
  fi
  LOG=""
  echo
  if [ -n "$kept" ]; then say "Guardian is removed. What it caught is kept in $DEST/Quarantine until you move it to the stick."
  elif [ -d "$DEST" ]; then say "Guardian is removed. Other Unbrick files in $DEST were left as they were."
  else say "Guardian is removed: nothing of it is left on this computer."; fi
  return 0
}

# What a removed Guardian caught, still on this computer because no stick was plugged in last time.
move_leftovers() {
  local stamp r
  stamp=$(date +%Y%m%d-%H%M%S)
  say "[1/1] Moving what Guardian caught to the stick"
  if [ ! -d "$STICK/Quarantine" ] || same_dir "$STICK" "$DEST"; then STICK=$(find_stick); fi
  r="$STICK/Quarantine/guardian-saved-$stamp"
  if [ -n "$STICK" ] && [ -d "$STICK/Quarantine" ] && mkdir -p "$r/Quarantine" "$r/Reports" \
     && cp -R "$DEST/Quarantine/." "$r/Quarantine/" && { [ ! -d "$DEST/Reports" ] || cp -R "$DEST/Reports/." "$r/Reports/"; }; then
    rm -rf "$DEST/Quarantine" "$DEST/Reports"; rmdir "$DEST" >/dev/null 2>&1
    say "  FIXED copied to the stick (Quarantine/guardian-saved-$stamp) and removed from this computer"
  else
    say "  The stick wasn't found or is full. Plug it in and run this again. Nothing was removed."
  fi
}

# =====================================================================================================
do_status() {
  local s n c last age
  echo "[1/1] Guardian status"
  if [ ! -d "$DEST/ScanAndFix" ] || [ ! -d "$MARK" ]; then
    echo "  Guardian isn't installed. To install: sudo bash \"$0\" install"; return 0
  fi
  echo "  installed in $DEST"
  if [ "$KIND" = linux ]; then
    s=$(systemctl is-active "$UNIT" 2>/dev/null)
    if [ "$s" = active ]; then echo "  protection: running (starts by itself at boot)"
    elif systemctl is-active -q unbrick-live.service 2>/dev/null; then echo "  protection: Unbrick Live (server mode) is doing the watching; Guardian's copy waits"
    elif ! systemctl is-enabled -q "$UNIT" 2>/dev/null; then echo "  WARNING: protection isn't set to start. Run install again."
    else echo "  WARNING: protection isn't running (it keeps retrying). Run install again if this lasts."; fi
  else
    if mac_running; then echo "  tripwire: running (checks every 5 seconds, starts by itself at boot)"
    elif [ -f "$PLIST" ]; then echo "  WARNING: tripwire isn't running. Restart the Mac, or run install again."
    else echo "  WARNING: tripwire isn't set to start. Run install again."; fi
    if [ -f "$DEST/Reports/tripwire-status.txt" ]; then echo "  last check: $(cut -c1-200 "$DEST/Reports/tripwire-status.txt")"; fi
  fi
  if pick_python; then
    set -- $(refs count)
    if [ "$1" = "?" ]; then echo "  reference files: couldn't be checked"
    else
      echo "  reference files: $1 intact$( [ "$2" -gt 0 ] && echo ", $2 CHANGED")$( [ "$3" -gt 0 ] && echo ", $3 unreadable$( [ "$(id -u)" != 0 ] && echo " (run status with sudo to check them all)")")"
      [ "$2" -gt 0 ] && echo "  ALERT a reference file was changed: plug in the stick and run Scan and Fix"
    fi
  fi
  n=""
  for s in "$DEST"/Tools/Linux/clamav-*/bin/clamscan "$DEST/Tools/Mac/clamav/bin/clamscan"; do [ -x "$s" ] && n=1; done
  if [ -n "$n" ]; then
    last=$(ls -t "$DEST/Tools/clamav-db" 2>/dev/null | head -1)
    if [ -n "$last" ]; then
      age=$(( ( $(date +%s) - $(stat -c %Y "$DEST/Tools/clamav-db/$last" 2>/dev/null || stat -f %m "$DEST/Tools/clamav-db/$last" 2>/dev/null || date +%s) ) / 86400 ))
      echo "  virus scanner: installed, definitions $age day(s) old$( [ "$age" -gt 30 ] && echo " (WARNING: old; plug in an updated stick and run install again)")"
    else echo "  virus scanner: installed, no definitions"; fi
  else echo "  virus scanner: not installed"; fi
  n=0
  [ -f "$DEST/Reports/alerts.log" ] && n=$(wc -l < "$DEST/Reports/alerts.log" | tr -d ' ')
  for s in "$DEST/Reports/guardian-live.log" "$DEST/Reports/tripwire.log"; do
    [ -f "$s" ] || continue
    c=$(grep -c " ALERT " "$s" 2>/dev/null); n=$(( n + ${c:-0} ))
  done
  if [ "$n" -gt 0 ]; then
    echo "  ALERT $n alert(s) recorded. Latest:"
    { cat "$DEST/Reports/alerts.log"; grep -h " ALERT " "$DEST/Reports/guardian-live.log" "$DEST/Reports/tripwire.log"; } 2>/dev/null | tail -3 | cut -c1-200 | sed 's/^/    /'
  else echo "  alerts: none"; fi
  s=$(ls "$DEST/Quarantine" 2>/dev/null | wc -l | tr -d ' ')
  [ "${s:-0}" -gt 0 ] && echo "  quarantine: $s item(s) in $DEST/Quarantine"
  return 0
}

case "$ACTION" in
  install)   do_install ;;
  uninstall|remove) do_uninstall ;;
  status)    do_status ;;
  ""|help|-h|--help) usage ;;
  *) echo "Unknown choice '$1'."; usage; exit 1 ;;
esac
exit 0
