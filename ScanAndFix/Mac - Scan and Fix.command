#!/bin/bash
# Double-click to scan and repair this Mac. Works with the bash that ships with macOS (3.2).
#   MODE=scan  change nothing, just report
#   MODE=ask   ask before every fix (the default)
#   MODE=auto  apply the safe fixes by itself; anything that removes or changes settings asks or is skipped
# Viruses are quarantined in an encrypted archive (password: infected), never auto-deleted.
# Nothing a person sees should ever be a raw error: problems are explained in one plain line, and the
# technical details go to a log file next to the quarantine folder.

# ---------- setup ----------
MODE=$(printf '%s' "${MODE:-ask}" | tr 'A-Z' 'a-z')
case "$MODE" in auto|scan|ask) ;; *) echo "Unknown mode '$MODE': using 'ask' (asks before every fix)."; MODE=ask;; esac
export MODE

STICK="$(cd "$(dirname "$0")/.." 2>/dev/null && pwd)"

TTY_OK=no
if { exec 3</dev/tty; } 2>/dev/null; then TTY_OK=yes; exec 3<&-; fi
IS_ROOT=no; [ "$(id -u)" = 0 ] && IS_ROOT=yes
# Apple silicon or Intel? (uname -m says x86_64 under Rosetta, so ask the hardware; old Intel macOS has no such key)
if [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ]; then ARM=1; else ARM=; fi

# Whose Mac is this? When run with admin rights, look at the person who started it, not root.
if [ "$IS_ROOT" = yes ]; then
  TUSER="${SUDO_USER:-}"
  if [ -z "$TUSER" ] || [ "$TUSER" = root ]; then TUSER=$(stat -f %Su /dev/console 2>/dev/null); fi
  case "$TUSER" in ""|root|_*) TUSER="";; esac
else TUSER=$(id -un 2>/dev/null); fi
USER_HOME="${UNBRICK_HOME:-}"      # the app says whose Mac it is
[ -d "$USER_HOME" ] || { [ -n "$TUSER" ] && USER_HOME=$(dscl . -read "/Users/$TUSER" NFSHomeDirectory 2>/dev/null | sed -e 's/^NFSHomeDirectory://' -e 's/^ *//' | grep . | head -1); }
[ -d "$USER_HOME" ] || USER_HOME="$HOME"
export UNBRICK_HOME="$USER_HOME"   # and the tools this script starts look there too
TUID=$(stat -f %u "$USER_HOME" 2>/dev/null)

STAMP=$(date +%F_%H%M)
HOST=$(scutil --get ComputerName 2>/dev/null || hostname -s 2>/dev/null || echo Mac)
HOST=$(printf '%s' "$HOST" | tr -c 'A-Za-z0-9._ -' '_')
PHOST=$(hostname -s 2>/dev/null || echo Mac)      # same name prepare-mac.sh, canary.py and the app's front page use
PHOST=$(printf '%s' "$PHOST" | tr -c 'A-Za-z0-9._-' '_')
REPORT="$STICK/Reports/$PHOST-$STAMP.txt"; QDIR="$STICK/Quarantine/$PHOST-$STAMP"; TMPBASE=""
if ! mkdir -p "$STICK/Reports" "$QDIR" 2>/dev/null || ! : >>"$REPORT" 2>/dev/null; then
  # stick full or read-only: keep going, save the report on this Mac instead
  # (a repair may quarantine files, so its folder must be one macOS never empties by itself)
  [ "$MODE" = scan ] || TMPBASE=$(mktemp -d "$USER_HOME/Unbrick-files.XXXXXX" 2>/dev/null)
  [ -n "$TMPBASE" ] || TMPBASE=$(mktemp -d "${TMPDIR:-/tmp}/unbrick.XXXXXX" 2>/dev/null || echo "${TMPDIR:-/tmp}")
  REPORT="$TMPBASE/$PHOST-$STAMP.txt"; QDIR="$TMPBASE/quarantine"; mkdir -p "$QDIR" 2>/dev/null
  echo "Note: the stick is full or read-only, so the report is saved on this Mac: $REPORT"
fi
DETAILS="$QDIR/details.log"
# Every raw error from here on goes to the details log, never to the screen.
exec 2>>"$DETAILS" || exec 2>/dev/null
# Two runs in the same minute share a report: remember where this one starts.
RSTART=$(( $(wc -l <"$REPORT") + 1 ))

say_() { echo "$*" | tee -a "$REPORT"; }
warn() { say_ "  WARNING: $*"; }
fixed() { say_ "  $(date +%H:%M:%S) FIXED $*"; }
pretty() { local p="$1"; case "$p" in "$USER_HOME"/*) p="~${p#"$USER_HOME"}";; esac; printf '%s' "$p"; }
num() { case "$1" in ''|*[!0-9]*) return 1;; *) return 0;; esac; }
human_age() {   # seconds -> "3 days" / "5 hours" / "12 minutes"
  local s=$1; [ "$s" -lt 0 ] && s=$(( -s ))
  if [ "$s" -lt 120 ]; then echo "a moment"
  elif [ "$s" -ge 172800 ]; then echo "$(( s / 86400 )) days"
  elif [ "$s" -ge 7200 ]; then echo "$(( s / 3600 )) hours"
  else echo "$(( s / 60 )) minutes"; fi
}
limit() {       # limit SECONDS command...: give up on a command that hangs (macOS has no timeout command, but has perl)
  local s=$1; shift
  if command -v perl >/dev/null; then perl -e 'alarm shift @ARGV; exec @ARGV or exit 127' "$s" "$@"; else "$@"; fi
}
path_of_url() { # file:///Applications/Caf%C3%A9.app/ -> /Applications/Café.app
  local p="${1#file://}"; p="${p%/}"; printf '%b' "${p//%/\\x}"
}
mb_of() { limit 60 du -sk "$1" 2>/dev/null | awk '{printf "%d", $1/1024}'; }

ask() {   # MODE=auto: yes to safe fixes. MODE=scan: change nothing. Otherwise ask.
  case "$MODE" in
    auto) say_ "$1 -> yes (automatic)"; return 0;;
    scan) say_ "${1%\?}: not done, this is only a check"; return 1;;
  esac
  if [ "$TTY_OK" != yes ]; then say_ "$1 -> skipped (no one here to answer)"; return 1; fi
  local a=""; printf '%s [y/N] ' "$1"; read -r a </dev/tty; echo "$1 -> ${a:-no}" >>"$REPORT"
  case "$a" in [yY]*) return 0;; *) return 1;; esac
}
as_root() {     # run one command with admin rights, quietly; fails if nobody can give them
  if [ "$IS_ROOT" = yes ]; then "$@"
  elif [ "$TTY_OK" = yes ] && command -v sudo >/dev/null; then sudo "$@" </dev/tty
  else return 1; fi
}
have_python() { # sets PY3. /usr/bin/python3 is only a stub until Apple's developer tools are installed
  local p; p=$(command -v python3) || return 1
  # with admin rights, never run a Python that the person's other programs could have changed (Homebrew's, or one in the home folder)
  if [ "$IS_ROOT" = yes ]; then case "$p" in /opt/*|/usr/local/*|"$USER_HOME"/*) p=/usr/bin/python3;; esac; fi
  if [ "$p" = /usr/bin/python3 ]; then xcode-select -p >/dev/null 2>&1 || return 1; fi
  PY3="$p"
}
UNSURE=""; unsure() { UNSURE="$UNSURE${UNSURE:+, }$1"; }                # what this run could not look at
DONE_WITH=""; done_with() { DONE_WITH="$DONE_WITH${DONE_WITH:+|}$1"; }   # warnings that were put right in this run
sig_of() {      # apple | unsigned | adhoc | missing | unknown | dev:<who signed it>
  local p="$1" out who
  [ -e "$p" ] || { echo missing; return; }
  out=$(limit 20 codesign -dv --verbose=2 "$p" 2>&1)
  case "$out" in
    *"not signed at all"*) echo unsigned;;
    *"Signature=adhoc"*) echo adhoc;;
    *"Authority=Software Signing"*|*"Authority=Apple Mac OS Application Signing"*) echo apple;;
    *Authority=*) who=$(printf '%s\n' "$out" | sed -n 's/^Authority=//p' | head -1 | sed -e 's/^Developer ID Application: //' -e 's/^Apple Development: //' -e 's/ ([A-Z0-9]*)$//'); echo "dev:$who";;
    *) echo unknown;;
  esac
}

# Stay out of the way: the person is still using this Mac. Lower processor priority for everything here, and for the
# long virus scan a gentler share of the disk too, where this macOS can do it.
renice 10 $$ >/dev/null 2>&1
GENTLE="nice -n 10"; taskpolicy -c utility true >/dev/null 2>&1 && GENTLE="nice -n 10 taskpolicy -c utility"

N=12
say_ "=== Scan & Fix: $HOST, $(date) ==="
case "$MODE" in scan) say_ "Mode: scan only (nothing is changed)";; auto) say_ "Mode: automatic (safe fixes only)";; *) say_ "Mode: ask before each fix";; esac
[ "$IS_ROOT" = yes ] || say_ "Note: running without admin rights, so a few checks may be limited."

# ---------- 1. disk health ----------
say_ ""; say_ "[1/$N] Disk health"
INFO=$(limit 60 diskutil info / 2>/dev/null)
if [ -z "$INFO" ]; then say_ "  could not read the disk details (diskutil did not answer); skipped"
else
  smart=$(printf '%s\n' "$INFO" | awk -F: '/SMART Status/{sub(/^ */,"",$2); print $2; exit}')
  media=$(printf '%s\n' "$INFO" | awk -F: '/Media Name/{sub(/^ */,"",$2); print $2; exit}')
  say_ "  ${media:+disk: $media, }health check (SMART): ${smart:-not reported by this disk}"
  case "$smart" in
    *Failing*|*failing*) warn "the disk reports it is FAILING. Back up your files now (Time Machine or copy them to another drive), then replace the disk.";;
  esac
fi

# ---------- 2. file system ----------
say_ ""; say_ "[2/$N] File system check"
# Checking the disk macOS runs from makes the whole Mac stop responding until it's done (Apple's own warning), so it's
# never done as part of a scan: only when a person asks for it.
VLOG=""; [ "${UNBRICK_VERIFY_DISK:-}" = 1 ] && { VLOG=$(diskutil verifyVolume / 2>&1); echo "$VLOG" >>"$DETAILS"; }
if [ -z "$VLOG" ]; then say_ "  left out on purpose: it would freeze the Mac for several minutes. If files are damaged, open Disk Utility and press First Aid when you can leave the Mac alone."
elif printf '%s\n' "$VLOG" | grep -q "appears to be OK"; then say_ "  OK: no file system errors"
elif printf '%s\n' "$VLOG" | grep -qiE "corrupt|invalid|incorrect|needs to be repaired|error.*found"; then
  warn "the startup disk has file system errors. Fixing it needs Recovery Mode: shut down, hold the power button (Apple silicon) or Command-R (Intel) at startup, then Options > Disk Utility > First Aid."
else say_ "  could not finish the check right now (the disk may be busy). Try again later, or run First Aid in Disk Utility."; fi

# ---------- 3. free space ----------
say_ ""; say_ "[3/$N] Free space and clean-up"
free_k=$(df -Pk / 2>/dev/null | awk 'NR==2{print $4}'); size_k=$(df -Pk / 2>/dev/null | awk 'NR==2{print $2}')
cfree=$(printf '%s\n' "$INFO" | sed -n 's/.*Container Free Space:.*(\([0-9]*\) Bytes).*/\1/p' | head -1)
num "$cfree" && free_k=$(( cfree / 1024 ))
LOW=no
if num "$free_k" && num "$size_k" && [ "$size_k" -gt 0 ]; then
  free_gb=$(( free_k * 1024 / 1000000000 )); size_gb=$(( size_k * 1024 / 1000000000 )); pct=$(( free_k * 100 / size_k ))
  say_ "  free space: ${free_gb} GB of ${size_gb} GB (${pct}%)"
  if [ "$free_gb" -lt 5 ]; then LOW=yes; warn "very little free space (${free_gb} GB). The Mac can freeze, apps can crash and updates fail below about 10 GB."
  elif [ "$free_gb" -lt 15 ]; then LOW=yes; warn "free space is low (${free_gb} GB). Try to keep at least 15 GB free."
  else say_ "  OK"; fi
else say_ "  could not read the free space; skipped"; fi
CACHES="$USER_HOME/Library/Caches"; cache_mb=0
if [ "$LOW" = yes ] || [ "$MODE" = ask ]; then cache_mb=$(mb_of "$CACHES"); num "$cache_mb" && [ -n "$USER_HOME" ] || cache_mb=0; fi
if [ "$LOW" = yes ]; then
  say_ "  Where the space could come from (nothing here is deleted for you):"
  for pair in "$USER_HOME/.Trash|the Trash (empty it from the Dock)" \
              "$USER_HOME/Downloads|Downloads (old installers and disk images)" \
              "$USER_HOME/Library/Application Support/MobileSync/Backup|old iPhone and iPad backups (Finder > your device > Manage Backups)" \
              "$USER_HOME/Library/Developer/Xcode/DerivedData|Xcode build files (safe to delete; Xcode rebuilds them)" \
              "$USER_HOME/Library/Developer/CoreSimulator|Xcode simulators (Xcode > Settings > Platforms)" \
              "$USER_HOME/Library/Containers/com.apple.mail/Data/Library/Mail Downloads|Mail attachments that were opened" \
              "$USER_HOME/Movies|Movies"; do
    p="${pair%%|*}"; what="${pair#*|}"; [ -d "$p" ] || continue
    m=$(mb_of "$p"); num "$m" || continue
    [ "$m" -ge 500 ] && say_ "    $(( m / 1024 )).$(( (m % 1024) * 10 / 1024 )) GB  $what"
  done
  snaps=$(tmutil listlocalsnapshots / 2>/dev/null | grep -c "com.apple.TimeMachine")
  num "$snaps" && [ "$snaps" -gt 0 ] && say_ "    $snaps Time Machine local snapshots (macOS removes these by itself when space runs out)"
  say_ "  Tip: Apple menu > System Settings > General > Storage shows what uses the space, with safe one-click clean-ups."
fi
# with plenty of space, clearing caches only makes apps slower for a while: offered to a person, never done by itself
if [ "$cache_mb" -ge 2048 ] || { [ "$LOW" = yes ] && [ "$cache_mb" -ge 100 ]; }; then
  if ask "  Clear the apps' temporary files, ${cache_mb} MB (safe; apps make them again; Apple's own are left alone)?"; then
    for c in "$CACHES"/* "$CACHES"/.[!.]*; do
      case "${c##*/}" in com.apple.*) continue;; esac
      # code editors keep their undo history of your files in here: that can't be made again
      [ -z "$(find "$c" -maxdepth 3 -name LocalHistory -print 2>/dev/null | head -1)" ] && rm -rf "$c" 2>/dev/null
    done
    after=$(mb_of "$CACHES"); num "$after" || after=$cache_mb
    if [ "$after" -lt "$cache_mb" ]; then fixed "cleared the apps' temporary files ($(( cache_mb - after )) MB freed)"
    else say_ "  nothing could be cleared (only Apple's own are left, or macOS protects them)"; fi
  fi
fi

# ---------- 4. date and time ----------
say_ ""; say_ "[4/$N] Date and time"
NET_REACHED=no
date_header() { curl -sI --max-time 8 "$@" https://www.apple.com 2>/dev/null | tr -d '\r' | awk 'tolower($1)=="date:"{sub(/^[^:]*:[ ]*/,""); print; exit}'; }
clock_offset() {   # sets OFF: seconds this Mac is ahead (+) or behind (-) of apple.com; empty if unknown
  local h r; OFF=""
  CERT_FAILED=no; h=$(date_header)
  if [ -z "$h" ]; then h=$(date_header -k); [ -n "$h" ] && CERT_FAILED=yes; fi
  [ -n "$h" ] || return 1
  NET_REACHED=yes
  r=$(LC_ALL=C date -j -u -f "%a, %d %b %Y %H:%M:%S" "${h% GMT}" +%s 2>/dev/null) || return 1
  num "$r" || return 1
  OFF=$(( $(date -u +%s) - r ))
}
clock_offset; off=$OFF
if num "${off#-}"; then
  aoff=${off#-}
  if [ "$aoff" -le 300 ]; then
    if [ "$aoff" -lt 60 ]; then say_ "  OK: the clock is right (within a minute of Apple's clock)"
    else say_ "  OK: the clock is right (within $(human_age "$aoff") of Apple's clock)"; fi
  else
    if [ "${off:0:1}" = "-" ]; then dir="behind (in the past)"; else dir="ahead (in the future)"; fi
    warn "this Mac's clock is $(human_age "$aoff") $dir. Wrong time breaks secure websites, Wi-Fi sign-in, iCloud and updates."
    [ "$CERT_FAILED" = yes ] && say_ "  (secure websites are already refusing to connect because of it)"
    nt=$(systemsetup -getusingnetworktime 2>/dev/null)
    case "$nt" in *Off*) say_ "  'Set time and date automatically' is switched off.";; esac
    if ask "  Set the clock from Apple's time server and keep it set automatically?"; then
      as_root systemsetup -setusingnetworktime on >/dev/null 2>&1
      as_root sntp -sS time.apple.com >/dev/null 2>&1
      clock_offset; off2=$OFF
      if num "${off2#-}" && [ "${off2#-}" -le 300 ]; then fixed "the clock is now correct"; done_with "clock is"
      else say_ "  could not set the clock automatically. Open System Settings > General > Date & Time and switch on 'Set time and date automatically'."; fi
    fi
  fi
else
  yr=$(date +%Y)
  say_ "  could not check the time online. This Mac says: $(date)"
  if num "$yr" && { [ "$yr" -lt 2025 ] || [ "$yr" -gt 2045 ]; }; then
    warn "the year looks wrong ($yr). Set the date in System Settings > General > Date & Time."; fi
fi

# ---------- 5. security settings ----------
say_ ""; say_ "[5/$N] Security protections"
sip=$(csrutil status 2>/dev/null)
case "$sip" in
  *"status: enabled."*) say_ "  System Integrity Protection: on (good)";;
  *"status: disabled"*) warn "System Integrity Protection is OFF. Malware can change macOS itself. To turn it on: start in Recovery Mode, open Terminal and type 'csrutil enable', then restart.";;
  *[Cc]ustom*|*unknown*) warn "System Integrity Protection is only partly on. To turn it fully on: start in Recovery Mode, open Terminal and type 'csrutil enable', then restart.";;
  *) say_ "  System Integrity Protection: could not be read";;
esac
gk=$(spctl --status 2>/dev/null)
case "$gk" in
  *"assessments enabled"*) say_ "  Gatekeeper (blocks unknown apps): on (good)";;
  *"assessments disabled"*) warn "Gatekeeper is OFF, so any downloaded app can run without a check. Turn it on in System Settings > Privacy & Security > 'Allow applications from: App Store and identified developers'.";;
  *) say_ "  Gatekeeper: could not be read";;
esac
fv=$(fdesetup status 2>/dev/null)
case "$fv" in
  *"is On"*) say_ "  FileVault disk encryption: on";;
  *"is Off"*) say_ "  FileVault disk encryption: off (if this Mac is lost or stolen, its files can be read. Turn on in System Settings > Privacy & Security > FileVault)";;
esac

# ---------- 6. backups ----------
say_ ""; say_ "[6/$N] Backups (Time Machine)"
dest=$(limit 60 tmutil destinationinfo 2>&1)
TMPL=/Library/Preferences/com.apple.TimeMachine.plist
# only finished backups count: the same list also holds dates of failed attempts and local snapshots
last=$(plutil -extract Destinations xml1 -o - "$TMPL" 2>/dev/null | awk '/<key>/{k=$0} /<date>/ && k ~ />(SnapshotDates|BACKUP_COMPLETED_DATE)</' | sed -n 's/.*<date>\(.*\)<\/date>.*/\1/p' | sort | tail -1)
last_s=""
[ -n "$last" ] && last_s=$(date -j -u -f "%Y-%m-%dT%H:%M:%SZ" "$last" +%s 2>/dev/null)
if ! num "$last_s"; then
  lb=$(limit 60 tmutil latestbackup 2>/dev/null | sed -n 's/.*\([0-9]\{4\}-[0-9][0-9]-[0-9][0-9]-[0-9]\{6\}\).*/\1/p' | tail -1)
  [ -n "$lb" ] && last_s=$(date -j -f "%Y-%m-%d-%H%M%S" "$lb" +%s 2>/dev/null)
fi
if num "$last_s"; then
  age=$(( $(date +%s) - last_s ))
  if [ "$age" -gt 1209600 ]; then warn "the last Time Machine backup was $(human_age "$age") ago. Plug in the backup drive (or check the network backup) so it can catch up."
  else say_ "  last backup: $(human_age "$age") ago (good)"; fi
elif printf '%s' "$dest" | grep -q "No destinations"; then
  warn "Time Machine is not set up, so unless you use another backup service, nothing is backing up this Mac. Plug in an external drive and choose it in System Settings > General > Time Machine."
elif printf '%s\n' "$dest" | grep -qE "^ID *:"; then say_ "  Time Machine is set up, but the date of the last backup could not be read (give the app Full Disk Access to check)."
else say_ "  could not read the Time Machine settings"; fi

# ---------- 7. things that start automatically ----------
say_ ""; say_ "[7/$N] Things that start automatically"
BASE="$STICK/Prepared/$PHOST/startup-paths.txt"
NOW=$(date +%s); RECENT=$(( 14 * 86400 )); n_items=0; n_bad=0; n_new=0
is_new_since_prep() {
  # Prepare can only list login items with admin rights: if it had none, an app here isn't news
  case "$1" in *.plist) ;; *) grep -q "^login item" "${BASE%paths.txt}items.txt" 2>/dev/null || return 1;; esac
  [ -f "$BASE" ] && ! grep -Fqx "$1" "$BASE" 2>/dev/null; }
n_calm=0; n_noted=0; n_more=0; STARTERS=()   # STARTERS: programs nobody vouches for, for the virus scan below
calm() {   # signed items: up to 10 new ones and 10 old ones are named, the rest are only counted
  if [ -n "$note" ]; then n_noted=$(( n_noted + 1 )); [ "$n_noted" -le 10 ] && { say_ "$1"; return; }
  else n_calm=$(( n_calm + 1 )); [ "$n_calm" -le 10 ] && { say_ "$1"; return; }; fi
  n_more=$(( n_more + 1 )); echo "$1" >>"$DETAILS"
}
# a command that fetches code and runs it, or unpacks hidden code; using curl or a log file in /tmp is ordinary
SNEAKY='(curl|wget)[^;]*[|] *(sudo +)?([^ ;|]*/)?((ba|z|da|k)?sh([^a-z]|$)|(python3?|perl|ruby|osascript)( -)? *([;&}]|$))|(curl|wget).*(chmod [^ ]*[+][^ ]*x|/tmp/.*[;&] *([^ ]*/)?(ba|z)?sh )|[$<][(] *(curl|wget)|base64 +(-d|-D|--decode)|b64decode|/dev/tcp/|/tmp/[.]'
report_item() {   # $1 label  $2 file that starts it  $3 program it runs  $4 kind (program|script|shell)
  local label="$1" src="$2" prog="$3" kind="$4" s note="" age m new=no
  n_items=$(( n_items + 1 ))
  m=$(stat -f %m "$src" 2>/dev/null)
  if num "$m" && [ $(( NOW - m )) -lt "$RECENT" ]; then new=yes; age=$(human_age $(( NOW - m ))); note=", added or changed $age ago"; n_new=$(( n_new + 1 )); fi
  if is_new_since_prep "$src"; then note="$note, new since this Mac was prepared"; fi
  if [ "$kind" = shell ]; then
    n_bad=$(( n_bad + 1 )); say_ "  $label: runs a shell command$note (file: $(pretty "$src"))"
    "$PB" -c "Print :ProgramArguments" "$src" 2>/dev/null | tr '\n' ' ' | grep -qE "$SNEAKY" && warn "$label downloads or hides what it runs. If you didn't set it up, get it looked at: $(pretty "$src")"
    return; fi
  s=$(sig_of "$prog")
  case "$s" in
    apple) calm "  $label: signed by Apple$note";;
    dev:*) calm "  $label: signed by ${s#dev:}$note";;
    missing) say_ "  $label: points to a program that no longer exists (left over from an uninstalled app; harmless)$note";;
    unsigned|adhoc)
      n_bad=$(( n_bad + 1 )); STARTERS=("${STARTERS[@]}" "$prog")
      # home-made scripts and developer tools are often unsigned: that alone is not a warning. One running from a place
      # real software doesn't live is, and so is a new unsigned program among the apps' own files, where adware hides.
      case "$prog" in /tmp/*|/private/tmp/*|/var/tmp/*|/private/var/tmp/*|/Users/Shared/*|*/Downloads/*) odd=yes;;
        "$USER_HOME"/.local/*|"$USER_HOME"/.cargo/*|"$USER_HOME"/.nvm/*|"$USER_HOME"/.npm*/*|"$USER_HOME"/.pyenv/*|"$USER_HOME"/.rbenv/*|"$USER_HOME"/.asdf/*|"$USER_HOME"/.volta/*|"$USER_HOME"/.bun/*|"$USER_HOME"/.deno/*|"$USER_HOME"/.docker/*|"$USER_HOME"/.nix-profile/*|*/.venv/*) odd=no;;   # where developer tools live
        */.[!.]*) odd=yes;;
        */Library/"Application Support"/*) odd=no; [ "$kind" = program ] && [ "$new" = yes ] && odd=yes;;
        *) odd=no;; esac
      if [ "$odd" = no ]; then say_ "  $label: not signed (common for scripts and developer tools)$note"
      elif [ "$kind" = script ]; then warn "$label runs an unsigned script: $(pretty "$prog")$note"
      else warn "$label runs an unsigned program: $(pretty "$prog")$note"; fi;;
    *) say_ "  $label: signature could not be checked ($(pretty "$prog"))$note";;
  esac
}
PB=/usr/libexec/PlistBuddy
for dir in "$USER_HOME/Library/LaunchAgents" /Library/LaunchAgents /Library/LaunchDaemons; do
  [ -d "$dir" ] || continue
  for f in "$dir"/*.plist; do
    [ -f "$f" ] || continue
    name=$(basename "$f" .plist)
    case "$name" in com.apple.*) continue;; esac
    prog=$("$PB" -c "Print :Program" "$f" 2>/dev/null); a0=$("$PB" -c "Print :ProgramArguments:0" "$f" 2>/dev/null)
    [ -z "$prog" ] && prog="$a0"
    if [ -z "$prog" ]; then n_items=$(( n_items + 1 )); say_ "  $name: no program listed (part of an app's helper set-up)"; continue; fi
    kind=program
    [ -f "$prog" ] && [ "$(head -c 2 "$prog" 2>/dev/null)" = "#!" ] && kind=script
    case "$(basename "$prog")" in
      sh|bash|zsh|dash|ksh|csh|tcsh|env|python|python3|perl|ruby|osascript|node)
        payload=""; i=1
        while [ $i -lt 12 ]; do
          arg=$("$PB" -c "Print :ProgramArguments:$i" "$f" 2>/dev/null) || break
          case "$arg" in -c|-[a-z]c|-[a-z][a-z]c) kind=shell; break;; -e) case "$(basename "$prog")" in osascript|perl|ruby|node) kind=shell; break;; esac;; esac
          case "$arg" in /*) if [ -f "$arg" ]; then case "$arg" in /bin/*|/usr/bin/*|/sbin/*|/usr/sbin/*|/System/*) ;; *) payload="$arg"; break;; esac; fi;; esac
          i=$(( i + 1 ))
        done
        [ -n "$payload" ] && { prog="$payload"; kind=script; };;
    esac
    case "$prog" in */*) ;; *) p=$(PATH=/usr/bin:/bin:/usr/sbin:/sbin command -v "$prog" 2>/dev/null); [ -n "$p" ] && prog="$p";; esac   # just a name: macOS looks it up
    case "$dir" in */LaunchDaemons) where="background service";; "$USER_HOME"/*) where="background agent, your account";; *) where="background agent";; esac
    report_item "$name ($where)" "$f" "$prog" "$kind"
  done
done
# Login items (System Settings > General > Login Items), macOS 13 and later. Apple's tool pops up a password box unless it
# already has admin rights, and a check must never do that: without them, say where to look instead.
if [ "$IS_ROOT" != yes ] && command -v sfltool >/dev/null; then say_ "  login items: not checked (needs admin rights). See them in System Settings > General > Login Items."
elif command -v sfltool >/dev/null; then
  limit 60 sfltool dumpbtm 2>/dev/null | tee "$QDIR/btm.txt" | awk '
    function out() { if (t ~ /login item/ && u != "" && u != "(null)" && d !~ /\[disabled/) print u; t=""; u=""; d="" }
    /^ #[0-9]+:$/       { out() }
    /^ +Type: /         { sub(/^ +Type: /,""); t=$0 }
    /^ +Disposition: /  { d=$0 }
    /^ +URL: /          { sub(/^ +URL: /,""); u=$0 }
    END                 { out() }' | sort -u >"$QDIR/login-items.txt" 2>/dev/null
  grep -q "Type: " "$QDIR/btm.txt" 2>/dev/null || say_ "  login items: could not be read. See them in System Settings > General > Login Items."
  rm -f "$QDIR/btm.txt"
  while IFS= read -r url; do
    p=$(path_of_url "$url")
    [ -n "$p" ] || continue
    case "$p" in /*) ;; *) note=""; n_items=$(( n_items + 1 )); calm "  $(basename "$p" .app) (login item): part of an installed app"; continue;; esac   # a helper, given relative to its app
    report_item "$(basename "$p" .app) (login item)" "$p" "$p" program
  done <"$QDIR/login-items.txt"
  rm -f "$QDIR/login-items.txt"
fi
[ "$n_more" -gt 0 ] && say_ "  and $n_more more like these, all signed"
if [ "$n_items" -eq 0 ]; then say_ "  no added background programs"
else say_ "  $n_items checked: $n_bad not signed, $n_new added or changed in the last 2 weeks. Nothing was removed."
  [ "$n_bad" -gt 0 ] && say_ "  If you don't recognise an unsigned item, don't delete it yourself: run 'Ask an AI' or a virus scan first. Login items can be switched off in System Settings > General > Login Items."
fi

# ---------- 8. crashes ----------
say_ ""; say_ "[8/$N] Apps that crashed recently"
crashes=$(find "$USER_HOME/Library/Logs/DiagnosticReports" /Library/Logs/DiagnosticReports -maxdepth 1 -type f ! -name '.*' \( -name '*.ips' -o -name '*.crash' -o -name '*.panic' \) -mtime -14 2>/dev/null \
  | sed -e 's#.*/##' -e 's/[-_][0-9]\{4\}-[0-9][0-9]-[0-9][0-9]-[0-9]\{6\}.*$//' -e 's/\.ips$//' -e 's/\.crash$//' -e 's/^ExcUserFault_//' \
  | grep -v -E '^(JetsamEvent|com\.apple\.|Resource|stacks|shutdown_stall|LowBattery|SiriSearchFeedback|$)' | sort | uniq -c | sort -rn)
if [ -z "$crashes" ]; then say_ "  none in the last 2 weeks"
else
  printf '%s\n' "$crashes" | head -12 | while read -r cnt app; do
    case "$app" in panic*|Kernel*)
      warn "this Mac restarted by itself after a serious error $cnt time$([ "$cnt" = 1 ] || echo s) in 2 weeks (kernel panic). Install macOS updates, unplug add-on devices, and run Apple Diagnostics (see step 10)."; continue;; esac
    if [ "$cnt" -ge 3 ]; then warn "$app keeps crashing ($cnt times in 2 weeks). Update it, or reinstall it if updating doesn't help."
    else say_ "  $app: crashed $cnt time$([ "$cnt" = 1 ] || echo s) in 2 weeks"; fi
  done
fi

# ---------- 9. browser notification spam ----------
say_ ""; say_ "[9/$N] Pop-ups from websites (browser notifications)"
say_ "  Fake 'virus found' pop-ups come from websites allowed to send notifications, not from real malware."
read -r -d '' NOTIFY_PY <<'PY'
import json, os, re, shutil, subprocess, sys, time
home, action, stamp, counts = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
BROWSERS = (("Chrome", "Google Chrome", "Library/Application Support/Google/Chrome"),
            ("Edge", "Microsoft Edge", "Library/Application Support/Microsoft Edge"),
            ("Brave", "Brave Browser", "Library/Application Support/BraveSoftware/Brave-Browser"))
# one everyday word ("news", "security", "gift") proves nothing: it takes two, or a cheap throw-away address with one
SCAMMY = re.compile(r"virus|malware|antivir|defend|protect|secur|clean|alert|warn|threat|scan|repair|"
                    r"prize|winner|reward|gift|captcha|robot|verif|allow|push|notif|click|tube|news", re.I)
CHEAP_TLDS = (".top", ".xyz", ".icu", ".buzz", ".click", ".monster", ".work", ".cfd", ".sbs", ".quest", ".rest", ".cyou", ".bond")

def host(pattern):
    h = re.sub(r"^[a-z-]+://", "", pattern.split(",")[0], flags=re.I).split("/")[0]
    if h.count(":") == 1: h = h.split(":")[0]
    return h.replace("[*.]", "").lower()

def scammy(h):
    words = {w.lower() for w in SCAMMY.findall(h)}; n = len(words - {"news", "tube"})     # real news sites mix these with others
    return n >= 2 or (len(words) >= 1 and h.endswith(CHEAP_TLDS))

def running(app):
    try: return subprocess.run(["pgrep", "-x", app], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    except Exception: return True   # unsure: treat as open, so nothing is changed

def allowed_sites(prefs):
    n = prefs.get("profile", {}).get("content_settings", {}).get("exceptions", {}).get("notifications", {})
    if not isinstance(n, dict): return n, []
    return n, [k for k, v in n.items() if isinstance(v, dict) and v.get("setting") == 1]

total = sus = unread = 0
for name, app, rel in BROWSERS:
    base = os.path.join(home, rel)
    if not os.path.isdir(base): continue
    try: profiles = sorted(d for d in os.listdir(base) if d not in ("System Profile", "Guest Profile") and os.path.isfile(os.path.join(base, d, "Preferences")))
    except OSError: print(f"  {name}: its settings could not be read; skipped"); unread += 1; continue
    for prof in profiles:
        p = os.path.join(base, prof, "Preferences"); label = name if prof == "Default" else f"{name} ({prof})"
        try:
            with open(p, encoding="utf-8") as f: prefs = json.load(f)
            notif, sites = allowed_sites(prefs)
        except Exception:
            print(f"  {label}: its settings file could not be read (damaged or in use); skipped"); unread += 1; continue
        if action == "list":
            if not sites: print(f"  {label}: no website may send notifications"); continue
            ask = os.environ.get("MODE") == "ask"        # someone who is asked about them has to see them
            print(f"  {label}: {len(sites)} website(s) may send notifications" + ("" if ask else " (only ones that look like scams are named here)"))
            for s in sites[:40] if ask else []:
                if not scammy(host(s)): print(f"    {host(s)}")
            for s in sites:
                h = host(s); bad = scammy(h); total += 1; sus += bad
                if bad and sus <= 10: print(f"    {h}   <-- looks like a scam")
            if sus > 10: print(f"    and {sus - 10} more that look like scams")
            continue
        targets = [s for s in sites if action == "all" or scammy(host(s))]
        if not targets: continue
        if running(app):
            print(f"  {label} is open, so its settings were not changed. Quit {name} (menu > Quit) and run Scan and Fix again."); continue
        bak = p + ".unbrick-backup-" + stamp; i = 2
        while os.path.exists(bak): bak = p + ".unbrick-backup-" + stamp + "-" + str(i); i += 1   # never overwrite an older backup
        try:
            st = os.stat(p); shutil.copy2(p, bak)
            try: os.chown(bak, st.st_uid, st.st_gid)
            except OSError: pass
        except Exception:
            print(f"  {label}: could not save a backup of its settings, so nothing was changed"); continue
        try:
            for s in targets: notif.pop(s, None)
            tmp = p + ".unbrick-tmp"
            with open(tmp, "w", encoding="utf-8") as f: json.dump(prefs, f, separators=(",", ":"))
            os.chmod(tmp, st.st_mode & 0o7777)
            try: os.chown(tmp, st.st_uid, st.st_gid)
            except OSError: pass
            os.replace(tmp, p)
            print(f"  {time.strftime('%H:%M:%S')} FIXED {label}: {len(targets)} website(s) can no longer send notifications (old settings backed up next to the original)")
        except Exception:
            try: os.remove(p + ".unbrick-tmp")
            except OSError: pass
            print(f"  {label}: could not change its settings; nothing was changed (backup kept)")
if action == "list":
    with open(counts, "w") as f: f.write(f"{total} {sus} {unread}\n")
PY
if ! have_python; then
  unsure "website pop-ups"; say_ "  skipped: needs Python 3, which this Mac doesn't have yet. To check by hand: in Chrome, Edge or Brave open Settings > Privacy and security > Site settings > Notifications."
else
  CNT="$QDIR/notify-counts.txt"; : >"$CNT" 2>/dev/null
  "$PY3" -I -c "$NOTIFY_PY" "$USER_HOME" list "$STAMP" "$CNT" 2>>"$DETAILS" | tee -a "$REPORT"
  unread=""; read -r total sus unread <"$CNT" 2>/dev/null; rm -f "$CNT"
  num "$total" || total=0; num "$sus" || sus=0
  num "$unread" || unread=1
  if [ "$total" -eq 0 ] && [ "$unread" -gt 0 ]; then say_ "  could not check every browser. To check by hand: in Chrome, Edge or Brave open Settings > Privacy and security > Site settings > Notifications."
  elif [ "$total" -eq 0 ]; then say_ "  none: no website in Chrome, Edge or Brave can send pop-ups"
  else
    [ "$sus" -gt 0 ] && warn "$sus website(s) that look like scams can send notifications. These cause fake virus pop-ups."
    if [ "$sus" -gt 0 ] && ask "  Stop the $sus scam-looking website(s) from sending notifications (browser settings are backed up first)?"; then
      out=$("$PY3" -I -c "$NOTIFY_PY" "$USER_HOME" sus "$STAMP" /dev/null 2>>"$DETAILS"); [ -n "$out" ] && say_ "$out"
      case "$out" in *"not changed"*|*"nothing was changed"*) ;; *FIXED*) done_with "website.s. that look like scams";; esac
    fi
    # the rest are usually wanted (mail, chat): only ever a question for a person, never part of a check or an automatic repair
    rest=$(( total - sus ))
    if [ "$rest" -gt 0 ] && [ "$MODE" = ask ] && ask "  Also stop the other $rest website(s)? Say no to keep ones you trust, like mail or chat"; then
      out=$("$PY3" -I -c "$NOTIFY_PY" "$USER_HOME" all "$STAMP" /dev/null 2>>"$DETAILS"); [ -n "$out" ] && say_ "$out"
    fi
  fi
fi
say_ "  To see or change the whole list yourself: Chrome, Edge, Brave: Settings > Privacy and security > Site settings > Notifications. Safari: Settings > Websites > Notifications. Firefox: Settings > Privacy & Security > Notifications."
say_ "  Tip: when a website asks to 'Allow notifications', choose Block. A real virus message never comes from a website."

# ---------- 10. battery, network, hardware ----------
say_ ""; say_ "[10/$N] Battery, network, hardware test"
BAT=$(limit 60 system_profiler SPPowerDataType 2>/dev/null)
# its wording follows the Mac's language, so ask the battery itself too
if ! printf '%s\n' "$BAT" | grep -q "Cycle Count"; then
  c=$(ioreg -r -c AppleSmartBattery 2>/dev/null | sed -n 's/^.*"CycleCount" = \([0-9][0-9]*\).*/\1/p' | head -1); [ -n "$c" ] && BAT="Cycle Count: $c"; fi
if printf '%s\n' "$BAT" | grep -q "Cycle Count"; then
  cyc=$(printf '%s\n' "$BAT" | awk -F: '/Cycle Count/{gsub(/ /,"",$2);print $2;exit}')
  cond=$(printf '%s\n' "$BAT" | awk -F: '/Condition/{sub(/^ */,"",$2);print $2;exit}')
  maxc=$(printf '%s\n' "$BAT" | awk -F: '/Maximum Capacity/{gsub(/[ %]/,"",$2);print $2;exit}')
  if [ -z "$maxc" ]; then   # older macOS (10.15, 11) doesn't print it: work it out from the battery's own numbers
    maxc=$(ioreg -r -c AppleSmartBattery 2>/dev/null | awk -F'= ' '/"AppleRawMaxCapacity" =/{r=$2} /"MaxCapacity" =/{m=$2} /"DesignCapacity" =/{d=$2}
           END{if(r=="")r=m; if(d>0 && r>100) printf "%d", r*100/d}')
  fi
  say_ "  battery: ${maxc:-?}% of its original capacity, ${cyc:-?} charge cycles, condition: ${cond:-unknown}"
  worn=no
  [ -n "$cond" ] && [ "$cond" != "Normal" ] && worn=yes
  num "$maxc" && [ "$maxc" -lt 80 ] && worn=yes
  num "$maxc" || { num "$cyc" && [ "$cyc" -gt 1000 ] && worn=yes; }   # many cycles only matter if the capacity isn't known
  [ "$worn" = yes ] && warn "the battery is worn. This laptop may shut down suddenly or not turn on away from the charger. Plan a battery replacement."
else say_ "  no battery (desktop Mac)"; fi
online() { ping -c1 -t3 1.1.1.1 >/dev/null 2>&1 || curl -sI --max-time 6 https://www.apple.com >/dev/null 2>&1 || curl -skI --max-time 6 https://www.apple.com >/dev/null 2>&1; }
if [ "$NET_REACHED" = yes ] || online; then say_ "  internet OK"
else
  warn "no internet connection. Check that Wi-Fi is on, then restart the router."
  if ask "  Refresh the network (clear the DNS cache and ask the router for a new address)?"; then
    ok=yes
    as_root dscacheutil -flushcache >/dev/null 2>&1 || ok=no
    as_root killall -HUP mDNSResponder >/dev/null 2>&1
    for dev in $(networksetup -listallhardwareports 2>/dev/null | awk '/^Device:/{print $2}'); do
      # renew only connections that already get their address automatically (never touch a fixed address)
      ipconfig getpacket "$dev" >/dev/null 2>&1 && as_root ipconfig set "$dev" DHCP >/dev/null 2>&1
    done
    if [ "$ok" = no ]; then say_ "  could not refresh the network: it needs admin rights. Restart the Mac and the router instead."
    else
      i=0; while [ $i -lt 10 ] && ! online; do sleep 2; i=$(( i + 1 )); done
      if online; then fixed "network refreshed: the internet works again"; done_with "no internet connection"
      else say_ "  still no internet. Check Wi-Fi is on and connected, then restart the router."; fi
    fi
  fi
fi
if [ -n "$ARM" ]; then say_ "  For a full hardware test: shut down, then hold the power button until the startup options appear and press Command-D for Apple Diagnostics."
else say_ "  For a full hardware test: shut down, then hold D at startup for Apple Diagnostics."
  say_ "  Power, fan, battery or startup trouble on an Intel Mac: reset NVRAM (hold Option-Command-P-R at startup for 20 seconds) and the SMC (see Guide/Old-Mac.md)."; fi

# ---------- 11. viruses ----------
say_ ""; say_ "[11/$N] Virus scan"
# First scanner that actually starts here: one already installed (only if root owns it and nobody else can change it,
# since the scan runs as root), then the stick's own copy, then the stick's copy for older Macs. A copy built for a
# newer macOS won't start on 10.15 or 11, so each one is tried.
safe_() {
  [ "$(id -u)" = 0 ] || return 0
  case $1 in "$STICK"/*) return 0;; esac
  for p in "$1" "$(dirname "$1")"; do
    set -- $(stat -L -f '%u %Lp' "$p" 2>/dev/null)
    [ "${1:-x}" = 0 ] || return 1
    case ${2:-777} in *[2367]? | *[2367]) return 1;; esac
  done; }
CLAM=""; CLAMDIR=""; HAVE=""; nv=0; gone=0      # viruses found, and how many of those are no longer there
for c in "$(command -v clamscan 2>/dev/null)" /usr/local/bin/clamscan /opt/local/bin/clamscan /opt/homebrew/bin/clamscan \
         "$STICK/Tools/Mac/clamav/bin/clamscan" "$STICK/Tools/Mac/clamav-legacy/bin/clamscan"; do
  [ -n "$c" ] && [ -x "$c" ] && safe_ "$c" || continue; HAVE=1
  if { "$c" --version; } >/dev/null 2>&1; then CLAM="$c"; CLAMDIR=$(dirname "$(dirname "$c")"); break; fi
done
DB="$STICK/Tools/clamav-db"
have_python && "$PY3" "$STICK/ScanAndFix/extra-sigs.py" --stick "$STICK" --offline >/dev/null 2>&1 || true   # Apple's own malware rules (XProtect)
[ -n "$CLAM" ] && [ -d "$CLAMDIR/etc/certs" ] && export CVD_CERTS_DIR="$CLAMDIR/etc/certs"
mem=$(( $(sysctl -n hw.memsize 2>/dev/null || echo 0) / 1048576 ))
free_pct=$(sysctl -n kern.memorystatus_level 2>/dev/null)     # how much memory macOS could hand out right now, in percent
if [ -z "$CLAM" ] && [ -n "$HAVE" ]; then
  unsure viruses; say_ "  NOTE: virus scan skipped. The virus scanner on this stick needs a newer macOS than this Mac has ($(sw_vers -productVersion 2>/dev/null))."
  say_ "  Other ways to scan this Mac are in Guide/Old-Mac.md."
elif [ "$mem" -lt 6000 ] && [ "${UNBRICK_FULL_SCAN:-}" != 1 ]; then
  unsure viruses; say_ "  skipped: the scanner needs over 1 GB of memory, which would bring a Mac with this little to a standstill. macOS's own scanner (XProtect) still runs."
elif [ -z "$CLAM" ]; then unsure viruses; say_ "  skipped: the virus scanner is missing from the stick. Update the stick with internet on: in the app, Settings > Check the stick > Update."
elif ! ls "$DB"/*.c[vl]d >/dev/null 2>&1; then
  unsure viruses; warn "the virus scan could not run: the virus definitions are missing from the stick. Update the stick with internet on: in the app, Settings > Check the stick > Update."
elif [ "${UNBRICK_FULL_SCAN:-}" != 1 ] && num "$free_pct" && [ "$free_pct" -lt $(( 160000 / mem + 5 )) ]; then   # it takes about 1.6 GB
  unsure viruses; say_ "  skipped for now: this Mac is short of free memory, and the scanner would make it freeze. Close some apps, or restart the Mac, then check again."
else
  ERRS="$QDIR/scan-errors.txt"; LIST="$QDIR/scan-list.txt"; : >"$LIST"
  # A check looks where malware arrives and starts from, in minutes. A repair looks through everything, likeliest places first.
  # Cloud folders are left out: just reading them would download every file in them.
  if [ "$MODE" = scan ]; then MINS=20; PLACES="Downloads Desktop"
    say_ "  quick scan: Downloads, Desktop and whatever starts by itself (Repair looks through all your files and apps). This usually takes a few minutes, and you can keep using the Mac."
  else MINS=180; PLACES="Downloads Desktop Documents"
    say_ "  scanning all your files and apps, except photos, contacts, calendars and files kept in the cloud. This can take an hour or more, and you can keep using the Mac."; fi
  num "${UNBRICK_SCAN_MINUTES:-}" && [ "$UNBRICK_SCAN_MINUTES" -gt 0 ] && MINS=$UNBRICK_SCAN_MINUTES
  SCAN=(); LISTED=()
  add() {   # a place to scan, unless it isn't there or is inside one already chosen (the same file twice would count as two viruses)
    local d; [ -e "$1" ] || return
    for d in "${SCAN[@]}" "${LISTED[@]}"; do case "$1/" in "$d"/*) return;; esac; done
    SCAN=("${SCAN[@]}" "$1")
  }
  for d in $PLACES; do
    d="$USER_HOME/$d"; [ -d "$d" ] || continue
    if ! limit 120 ls "$d" >/dev/null 2>&1; then
      unsure "${d##*/} for viruses"; say_ "  NOT scanned: $(pretty "$d"). macOS keeps it private. Allow it in System Settings > Privacy & Security > Files and Folders, then scan again."; continue; fi
    # iCloud (or OneDrive, through a link) can keep these online only, and reading such a file downloads it: macOS marks
    # it "dataless" (10.15 and later; before that find knows no such mark, and iCloud used tiny stand-in files instead).
    cloud=$(limit 60 find -H "$d" -flags +dataless -print -quit 2>/dev/null); rc=$?
    if [ -z "$cloud" ] && [ "$rc" -le 128 ] && [ ! -L "$d" ]; then add "$d"; continue; fi
    LISTED=("${LISTED[@]}" "$d")
    limit 120 find -H "$d" -flags +dataless -prune -o -type f -print >>"$LIST" 2>/dev/null; rc=$?
    if [ "$rc" -gt 128 ]; then unsure "all of ${d##*/} for viruses"; say_ "  $(pretty "$d"): only partly scanned. It holds a great many files, and some may be only in the cloud."
    else say_ "  $(pretty "$d"): files that are only in the cloud are left out, because scanning would download them. The ones on this Mac are scanned."; fi
  done
  if [ "$MODE" = scan ]; then
    for d in "$USER_HOME/Library/LaunchAgents" /Library/LaunchAgents /Library/LaunchDaemons /Users/Shared; do add "$d"; done
    for d in "$USER_HOME"/.[!.]*; do [ -f "$d" ] && [ ! -L "$d" ] && add "$d"; done   # malware likes hidden files in the home folder
  else
    for d in "$USER_HOME"/* "$USER_HOME"/.[!.]*; do       # not the links: they often lead to a cloud folder
      case "$d" in "$USER_HOME/Downloads"|"$USER_HOME/Desktop"|"$USER_HOME/Documents") ;; *) [ -L "$d" ] || add "$d";; esac
    done
    add /Users/Shared; SCAN=("${SCAN[@]}" /Applications /Library)
  fi
  for d in "${STARTERS[@]}"; do add "$d"; done
  # a folder that is partly in the cloud is given file by file, and then the scanner wants everything in one list
  if [ -s "$LIST" ]; then printf '%s\n' "${SCAN[@]}" >>"$LIST"; SCAN=(--file-list="$LIST"); fi
  still_going() {   # a sign of life now and then, on the screen only
    local t=0
    while kill -0 $$ 2>/dev/null; do
      sleep 5 >/dev/null 2>&1; t=$(( t + 5 ))
      if [ "$t" = 60 ]; then echo "  still scanning: 1 minute so far"; elif [ $(( t % 300 )) = 0 ]; then echo "  still scanning: $(( t / 60 )) minutes so far"; fi
    done
  }
  still_going </dev/null & TICK=$!
  limit $(( MINS * 60 )) $GENTLE "$CLAM" --database="$DB" -r -i --no-summary --exclude-dir=Quarantine --exclude-dir="Library/Mobile Documents" --exclude-dir="Library/CloudStorage" \
    --exclude-dir='[.]photoslibrary(/|$)' --exclude-dir="Library/Application Support/AddressBook" --exclude-dir="Library/Calendars" --exclude-dir="Library/Reminders" "${SCAN[@]}" 2>"$ERRS" | { nf=0; ngone=0; while IFS= read -r line; do
    case "$line" in *" FOUND") ;; *) continue;; esac
    f="${line%: *}"; sig="${line##*: }"; sig="${sig% FOUND}"
    nf=$(( nf + 1 ))
    if [ "$MODE" = ask ] || [ "$nf" -le 10 ]; then say_ "  FOUND: $sig in $(pretty "$f")"
    else echo "  FOUND: $sig in $(pretty "$f")" >>"$DETAILS"; fi        # don't flood the report: the rest go in the details log
    if [ "$TTY_OK" = yes ] && [ "$MODE" = ask ]; then
      kill -STOP "$TICK" 2>/dev/null      # nothing may print over the question
      bash "$STICK/ScanAndFix/quarantine.sh" "$f" "$sig" "$QDIR" "$REPORT" </dev/tty 2>/dev/tty      # its question goes to the error channel, which is a log file here
      kill -CONT "$TICK" 2>/dev/null
    elif [ "$nf" -le 10 ] || [ "$MODE" != scan ]; then
      # its size, dates and signature go in the details log; what was done about it is what matters here
      out=$(bash "$STICK/ScanAndFix/quarantine.sh" "$f" "$sig" "$QDIR" "$DETAILS" </dev/null)
      out=$(printf '%s\n' "$out" | grep -E "look it up|locked in quarantine|left in place|removed|already gone|WARNING" | grep -v "scan only")
      [ "$nf" -le 10 ] && [ -n "$out" ] && say_ "$out"
    fi
    [ -e "$f" ] || ngone=$(( ngone + 1 ))
  done
  [ "$nf" -gt 10 ] && [ "$MODE" != ask ] && say_ "  and $(( nf - 10 )) more, listed in $DETAILS"
  echo "$nf $ngone" >"$QDIR/tally.txt"; }
  rc=${PIPESTATUS[0]}   # 0 nothing, 1 found, 2 some files or the whole scan failed, 142: out of time, more: it was cut short
  kill "$TICK"; wait "$TICK"; rm -f "$LIST"
  read -r nv gone <"$QDIR/tally.txt"; rm -f "$QDIR/tally.txt"
  if [ "$rc" -gt 1 ] && grep -qiE "Library not loaded:|^dyld|Bad CPU type|cannot execute" "$ERRS" 2>/dev/null; then
    unsure viruses; warn "the virus scan could not run: the scanner on the stick doesn't work on this Mac. Update the stick with internet on: in the app, Settings > Check the stick > Update."
  elif [ "$rc" = 2 ] && grep -E "^ERROR: [^/]*$" "$ERRS" 2>/dev/null | grep -qi "memory"; then
    unsure viruses; warn "the virus scan could not run: this Mac didn't have enough free memory. Close other apps and try again."
  elif [ "$rc" = 2 ] && grep -qE "^ERROR: [^/]*$" "$ERRS" 2>/dev/null; then   # problems with single files always name the file
    unsure viruses; warn "the virus scan could not run: the virus definitions on the stick are damaged or too old. Update the stick with internet on: in the app, Settings > Check the stick > Update."
  elif [ "$rc" = 142 ]; then unsure "some files for viruses"; say_ "  stopped after $MINS minutes, so it doesn't go on all day. The likeliest places come first, but some files were not checked."
  elif [ "$rc" -gt 2 ]; then unsure "some files for viruses"; warn "the virus scan stopped before it finished, so some files were not checked. Close other apps and scan again."
  elif [ "${nv:-0}" = 0 ]; then say_ "  nothing found in the places scanned"; fi
  grep -q "older than 7 days" "$ERRS" 2>/dev/null && say_ "  The virus definitions on the stick are over a week old. Update the stick with internet on: in the app, Settings > Check the stick > Update."
  skipped=$(grep -ciE "Permission denied|Operation not permitted|Can't open" "$ERRS" 2>/dev/null); num "$skipped" || skipped=0
  [ "$skipped" -gt 0 ] && say_ "  ($skipped files could not be read because macOS protects them. To scan everything, allow the app you started this from, Unbrick or Terminal, in System Settings > Privacy & Security > Full Disk Access.)"
fi

# ---------- 12. scams ----------
say_ ""; say_ "[12/$N] Scams: remote control, hijacked web settings, planted certificates"
if ! have_python; then unsure scams; say_ "  skipped: needs Python 3, which this Mac doesn't have yet."
else
  MODE="$MODE" "$PY3" "$STICK/ScanAndFix/scamcheck.py" --stick "$STICK" 2>>"$DETAILS" | awk -v said="$QDIR/scam-said.txt" '
    /^[ \t]*$/ { next }
    sub(/^\[Scam check\] /, "") { if (h != "") print "  " h; h=$0; fflush(); next }
    /^(Scam check|Result):/ { print > said; if (!/could/) next }      # its own summary goes into the answer at the end
    h != "" && /^  none/ { print "  " h ": " substr($0, 3); h=""; fflush(); next }
    { if (h != "") print "  " h ":"; h=""; print; fflush() }' | tee -a "$REPORT"
  [ "${PIPESTATUS[0]}" -le 1 ] || { unsure scams; say_ "  the scam check could not finish"; }
fi

# ---------- the answer ----------
# One last line: how it went, and the one thing to do first. Most urgent at the top of this list.
RUN=$(tail -n "+$RSTART" "$REPORT")
OPEN=$(printf '%s\n' "$RUN" | sed '/^\[12\//,$d' | grep -E '^ *WARNING: ' | grep -vE "${DONE_WITH:-^$}"); n=$(printf '%s' "$OPEN" | grep -c .)
SAID=$(cat "$QDIR/scam-said.txt" 2>/dev/null); rm -f "$QDIR/scam-said.txt"      # the scam check knows best what it has already put right
SCAMS=$(printf '%s\n' "$RUN" | sed -n '/^\[12\//,$p' | grep -E '^ *WARNING: '); ns=$(printf '%s' "$SCAMS" | grep -c .)
case "$SAID" in *"put right"*) ns=0;; "Scam check: "[0-9]*) ns=${SAID#Scam check: }; ns=${ns%%[!0-9]*};; esac
[ "$ns" -gt 0 ] && { n=$(( n + ns )); OPEN="$OPEN
$SCAMS"; }
nfix=$(printf '%s\n' "$RUN" | grep -cE '^ *[0-9:]{8} FIXED ')
first=""
while IFS='#' read -r what todo; do
  [ -n "$first" ] || ! printf '%s\n' "$OPEN" | grep -qE "$what" || first="$todo"
done <<'FIRST'
it is FAILING#copy your files to another drive today, because this disk says it is about to fail.
very little free space#free some space, because the Mac can freeze when it is this full. Empty the Bin, then look in Downloads.
no internet connection#get the internet back: check that Wi-Fi is on, then restart the router.
file system errors#run First Aid from Recovery Mode, as step 2 describes.
downloads or hides what it runs#look at the start-up item named in step 7, and get it checked if you didn't set it up.
runs an unsigned#look at the start-up item named in step 7, and get it checked if you don't know it.
stranger control#SCAM check that you know the remote-control program named in step 12. If you don't, remove it.
hosts file|proxy|certificate|browser extension|configuration profile#SCAM look at step 12: something there can change or read what you do online.
that look like scams#quit your browser, then choose Repair to stop the scam websites sending pop-ups.
restarted by itself#install the latest macOS update and unplug add-on devices, because the Mac has been crashing.
clock is|year looks wrong#set the clock in System Settings > General > Date & Time.
Protection is |Gatekeeper is OFF#switch the protection named in step 5 back on.
virus scan #put the virus scan right, as step 11 says, then check again.
free space is low#free some space: Apple menu > System Settings > General > Storage shows what uses it.
Time Machine#plug in a spare drive and let Time Machine back up your files.
keeps crashing#update the app named in step 8, or reinstall it.
battery is worn#plan a new battery, and keep the charger close until then.
FIRST
case "$first" in "SCAM "*) case "$SAID" in *"Next: "*) first=${SAID#*Next: };; *) first=${first#SCAM };; esac;; esac
num "$nv" && num "$gone" || { nv=0; gone=0; }
if [ "$nv" -gt 0 ]; then
  if [ "$nv" = 1 ]; then files="1 file looks like a virus"; them="it is"; else files="$nv files look like viruses"; them="they are all"; fi
  if [ "$MODE" = scan ]; then answer="$files. Do this first: choose Repair, which locks them away safely."
  elif [ "$gone" -ge "$nv" ]; then answer="$files, and $them locked away and can't run. Do this next: check once more, to be sure nothing is left."
  else answer="$files, and $(( nv - gone )) of $nv $([ $(( nv - gone )) = 1 ] && echo is || echo are) still in place. Do this first: read what step 11 says next to each one."; fi
  [ "$n" -gt 0 ] && answer="$answer Other things to look at: $n, listed above."
elif [ "$n" = 1 ]; then answer="1 thing needs your attention. Do this: ${first:-read the line about it above.}"
elif [ "$n" -gt 1 ]; then answer="$n things need your attention. Do this first: ${first:-read the lines about them above.}"
elif [ -n "$UNSURE" ]; then answer="nothing wrong in what could be checked."
else answer="all good. Nothing here needs your attention."; fi
[ "$nfix" -gt 0 ] && answer="$nfix $([ "$nfix" = 1 ] && echo thing || echo things) put right. $answer"
[ -n "$UNSURE" ] && answer="$answer Not checked: $UNSURE (the steps above say why)."
say_ ""; say_ "Done. Report saved to $REPORT"
say_ "Result: $answer"
case "$TMPBASE" in */Unbrick-files.??????|*/unbrick.??????) [ "$IS_ROOT" = yes ] && num "$TUID" && chown -R "$TUID" "$TMPBASE";; esac   # so the person can open their own report
if [ "$MODE" = ask ] && [ "$TTY_OK" = yes ]; then
  printf 'Ask an AI (Claude or ChatGPT) to help fix what was found? [y/N] '; a=""; read -r a </dev/tty
  case "$a" in [yY]*) bash "$STICK/ScanAndFix/ai-help.sh" "$REPORT" </dev/tty 2>/dev/tty;; esac
fi
if [ "$TTY_OK" = yes ] && [ -t 1 ]; then printf 'Press Enter to close '; read -r _ </dev/tty; fi
exit 0
