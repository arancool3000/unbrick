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
STAMP=$(date +%F_%H%M)
HOST=$(scutil --get ComputerName 2>/dev/null || hostname -s 2>/dev/null || echo Mac)
HOST=$(printf '%s' "$HOST" | tr -c 'A-Za-z0-9._ -' '_')
PHOST=$(hostname -s 2>/dev/null || echo Mac)      # same name prepare-mac.sh and canary.py use
REPORT="$STICK/Reports/$HOST-$STAMP.txt"; QDIR="$STICK/Quarantine/$HOST-$STAMP"
if ! mkdir -p "$STICK/Reports" "$QDIR" 2>/dev/null || ! : >>"$REPORT" 2>/dev/null; then
  # stick full or read-only: keep going, save the report on this Mac instead
  # (a repair may quarantine files, so its folder must be one macOS never empties by itself)
  TMPBASE=""; [ "$MODE" = scan ] || TMPBASE=$(mktemp -d "$HOME/Unbrick-files.XXXXXX" 2>/dev/null)
  [ -n "$TMPBASE" ] || TMPBASE=$(mktemp -d "${TMPDIR:-/tmp}/unbrick.XXXXXX" 2>/dev/null || echo "${TMPDIR:-/tmp}")
  REPORT="$TMPBASE/$HOST-$STAMP.txt"; QDIR="$TMPBASE/quarantine"; mkdir -p "$QDIR" 2>/dev/null
  echo "Note: the stick is full or read-only, so the report is saved on this Mac: $REPORT"
fi
DETAILS="$QDIR/details.log"
# Every raw error from here on goes to the details log, never to the screen.
exec 2>>"$DETAILS" || exec 2>/dev/null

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
USER_HOME=""
[ -n "$TUSER" ] && USER_HOME=$(dscl . -read "/Users/$TUSER" NFSHomeDirectory 2>/dev/null | sed -e 's/^NFSHomeDirectory://' -e 's/^ *//' | grep . | head -1)
[ -d "$USER_HOME" ] || USER_HOME="$HOME"
TUID=$(stat -f %u "$USER_HOME" 2>/dev/null)

say_() { echo "$*" | tee -a "$REPORT"; }
warn() { say_ "  WARNING: $*"; }
fixed() { say_ "  $(date +%H:%M:%S) FIXED $*"; }
pretty() { local p="$1"; case "$p" in "$USER_HOME"/*) p="~${p#"$USER_HOME"}";; esac; printf '%s' "$p"; }
num() { case "$1" in ''|*[!0-9]*) return 1;; *) return 0;; esac; }
human_age() {   # seconds -> "3 days" / "5 hours" / "12 minutes"
  local s=$1; [ "$s" -lt 0 ] && s=$(( -s ))
  if [ "$s" -ge 172800 ]; then echo "$(( s / 86400 )) days"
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
mb_of() { du -sk "$1" 2>/dev/null | awk '{printf "%d", $1/1024}'; }

ask() {   # MODE=auto: yes to safe fixes. MODE=scan: change nothing. Otherwise ask.
  case "$MODE" in
    auto) say_ "$1 -> yes (automatic)"; return 0;;
    scan) say_ "$1 -> skipped (scan only)"; return 1;;
  esac
  if [ "$TTY_OK" != yes ]; then say_ "$1 -> skipped (no one here to answer)"; return 1; fi
  local a=""; printf '%s [y/N] ' "$1"; read -r a </dev/tty; echo "$1 -> ${a:-no}" >>"$REPORT"
  case "$a" in [yY]*) return 0;; *) return 1;; esac
}
ask_person() {  # like ask, but automatic mode never says yes: only a person can approve this
  if [ "$MODE" = auto ]; then say_ "$1 -> left as it is (needs your OK: choose 'Scan, and ask me before each fix')"; return 1; fi
  ask "$1"
}
as_root() {     # run one command with admin rights, quietly; fails if nobody can give them
  if [ "$IS_ROOT" = yes ]; then "$@"
  elif [ "$TTY_OK" = yes ] && command -v sudo >/dev/null; then sudo "$@" </dev/tty
  else return 1; fi
}
have_python() { # /usr/bin/python3 is only a stub until Apple's developer tools are installed
  local p; p=$(command -v python3) || return 1
  if [ "$p" = /usr/bin/python3 ]; then xcode-select -p >/dev/null 2>&1 || return 1; fi
  return 0
}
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

N=11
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
say_ ""; say_ "[2/$N] File system check (read-only)"
# Checking the disk macOS runs from makes the whole Mac stop responding until it's done (Apple's own warning), so it's
# never done as part of a scan: only when a person asks for it.
VLOG=""; [ "${UNBRICK_VERIFY_DISK:-}" = 1 ] && { VLOG=$(diskutil verifyVolume / 2>&1); echo "$VLOG" >>"$DETAILS"; }
if [ -z "$VLOG" ]; then say_ "  not checked: it would freeze the Mac for several minutes. If files are damaged or the Mac acts oddly, open Disk Utility, pick your disk and press First Aid when you can leave it alone."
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
  free_gb=$(( free_k / 1048576 )); size_gb=$(( size_k / 1048576 )); pct=$(( free_k * 100 / size_k ))
  say_ "  free space: ${free_gb} GB of ${size_gb} GB (${pct}%)"
  if [ "$free_gb" -lt 5 ]; then LOW=yes; warn "very little free space (${free_gb} GB). The Mac can freeze, apps can crash and updates fail below about 10 GB."
  elif [ "$free_gb" -lt 15 ]; then LOW=yes; warn "free space is low (${free_gb} GB). Try to keep at least 15 GB free."
  else say_ "  OK"; fi
else say_ "  could not read the free space; skipped"; fi
CACHES="$USER_HOME/Library/Caches"
cache_mb=$(mb_of "$CACHES"); num "$cache_mb" || cache_mb=0
say_ "  app caches: ${cache_mb} MB"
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
if [ "$LOW" = yes ] || [ "$cache_mb" -ge 2048 ]; then
  if [ -d "$CACHES" ] && ask "  Clear app caches (safe; apps rebuild them; Apple's own caches are left alone)?"; then
    find "$CACHES" -mindepth 1 -maxdepth 1 ! -name 'com.apple.*' -exec rm -rf {} + 2>/dev/null
    after=$(mb_of "$CACHES"); num "$after" || after=$cache_mb
    if [ "$after" -lt "$cache_mb" ]; then fixed "app caches cleared ($(( cache_mb - after )) MB freed)"
    else say_ "  nothing could be cleared (only Apple's own caches are left, or macOS protects them)"; fi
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
      if num "${off2#-}" && [ "${off2#-}" -le 300 ]; then fixed "the clock is now correct"
      else say_ "  could not set the clock automatically. Open System Settings > General > Date & Time and switch on 'Set time and date automatically'."; fi
    fi
  fi
else
  yr=$(date +%Y)
  say_ "  could not check the time online (no internet connection). This Mac says: $(date)"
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
n_calm=0; calm() { n_calm=$(( n_calm + 1 )); if [ -n "$note" ] || [ "$n_calm" -le 10 ]; then say_ "$1"; else n_more=$(( n_more + 1 )); echo "$1" >>"$DETAILS"; fi; }; n_more=0
# a command that fetches code and runs it, or unpacks hidden code; using curl or a log file in /tmp is ordinary
SNEAKY='(curl|wget)[^;]*[|] *(sudo +)?([^ ;|]*/)?((ba|z|da|k)?sh([^a-z]|$)|(python3?|perl|ruby|osascript)( -)? *([;&}]|$))|(curl|wget).*(chmod [^ ]*[+][^ ]*x|/tmp/.*[;&] *([^ ]*/)?(ba|z)?sh )|[$<][(] *(curl|wget)|base64 +(-d|-D|--decode)|/tmp/[.]'
report_item() {   # $1 label  $2 file that starts it  $3 program it runs  $4 kind (program|script|shell)
  local label="$1" src="$2" prog="$3" kind="$4" s note="" age m
  n_items=$(( n_items + 1 ))
  m=$(stat -f %m "$src" 2>/dev/null)
  if num "$m" && [ $(( NOW - m )) -lt "$RECENT" ]; then age=$(human_age $(( NOW - m ))); note=", added or changed $age ago"; n_new=$(( n_new + 1 )); fi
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
      n_bad=$(( n_bad + 1 ))
      # home-made scripts and developer tools are often unsigned: that alone is not a warning. New ones, or ones running
      # from places real software doesn't live, are.
      case "$prog" in /tmp/*|/private/tmp/*|/var/tmp/*|/private/var/tmp/*|/Users/Shared/*|*/Downloads/*) odd=yes;;
        "$USER_HOME"/.local/*|"$USER_HOME"/.cargo/*|"$USER_HOME"/.nvm/*|"$USER_HOME"/.npm*/*|"$USER_HOME"/.pyenv/*|"$USER_HOME"/.rbenv/*|"$USER_HOME"/.asdf/*|"$USER_HOME"/.volta/*|"$USER_HOME"/.bun/*|"$USER_HOME"/.deno/*|"$USER_HOME"/.docker/*|"$USER_HOME"/.nix-profile/*|*/.venv/*) odd=no;;   # where developer tools live
        */.[!.]*) odd=yes;; *) odd=no;; esac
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
    /^ #[0-9]+:$/ { if (t ~ /login item/ && u != "" && u != "(null)") print u; t=""; u="" }
    /^ +Type: /   { sub(/^ +Type: /,""); t=$0 }
    /^ +URL: /    { sub(/^ +URL: /,""); u=$0 }
    END           { if (t ~ /login item/ && u != "" && u != "(null)") print u }' | sort -u >"$QDIR/login-items.txt" 2>/dev/null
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
      warn "this Mac restarted by itself after a serious error $cnt time(s) in 2 weeks (kernel panic). Install macOS updates, unplug add-on devices, and run Apple Diagnostics (see step $(( N - 1 )))."; continue;; esac
    if [ "$cnt" -ge 3 ]; then warn "$app keeps crashing ($cnt times in 2 weeks). Update it, or reinstall it if updating doesn't help."
    else say_ "  $app: crashed $cnt time(s) in 2 weeks"; fi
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
            print(f"  {label}: {len(sites)} website(s) may send notifications (only ones that look like scams are named here)")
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
  say_ "  skipped: needs Python 3, which this Mac doesn't have yet. To check by hand: in Chrome, Edge or Brave open Settings > Privacy and security > Site settings > Notifications."
else
  CNT="$QDIR/notify-counts.txt"; : >"$CNT" 2>/dev/null
  python3 -I -c "$NOTIFY_PY" "$USER_HOME" list "$STAMP" "$CNT" 2>>"$DETAILS" | tee -a "$REPORT"
  unread=""; read -r total sus unread <"$CNT" 2>/dev/null; rm -f "$CNT"
  num "$total" || total=0; num "$sus" || sus=0
  num "$unread" || unread=1
  if [ "$total" -eq 0 ] && [ "$unread" -gt 0 ]; then say_ "  could not check every browser. To check by hand: in Chrome, Edge or Brave open Settings > Privacy and security > Site settings > Notifications."
  elif [ "$total" -eq 0 ]; then say_ "  none: no website in Chrome, Edge or Brave can send pop-ups"
  else
    [ "$sus" -gt 0 ] && warn "$sus website(s) that look like scams can send notifications. These cause fake virus pop-ups."
    if [ "$sus" -gt 0 ] && ask "  Stop the $sus scam-looking website(s) from sending notifications (browser settings are backed up first)?"; then
      python3 -I -c "$NOTIFY_PY" "$USER_HOME" sus "$STAMP" /dev/null 2>>"$DETAILS" | tee -a "$REPORT"
    fi
    rest=$(( total - sus ))
    if [ "$rest" -gt 0 ] && ask_person "  Also stop the other $rest website(s)? Say no to keep ones you trust, like mail or chat"; then
      python3 -I -c "$NOTIFY_PY" "$USER_HOME" all "$STAMP" /dev/null 2>>"$DETAILS" | tee -a "$REPORT"
    fi
  fi
fi
say_ "  Safari: Safari > Settings > Websites > Notifications. Firefox: Settings > Privacy & Security > Notifications."
say_ "  Tip: when a website asks to 'Allow notifications', choose Block. Real virus warnings never come from a website."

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
  say_ "  no internet connection"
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
      if online; then fixed "network refreshed: the internet works again"
      else say_ "  still no internet. Check Wi-Fi is on and connected, then restart the router."; fi
    fi
  fi
fi
if [ -n "$ARM" ]; then say_ "  For a full hardware test: shut down, then hold the power button until the startup options appear and press Command-D for Apple Diagnostics."
else say_ "  For a full hardware test: shut down, then hold D at startup for Apple Diagnostics."
  say_ "  Power, fan, battery or startup trouble on an Intel Mac: reset NVRAM (hold Option-Command-P-R at startup for 20 seconds) and the SMC (see Guide/Old-Mac.md)."; fi

# ---------- 11. viruses ----------
say_ ""; say_ "[11/$N] Virus scan (ClamAV)"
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
CLAM=""; CLAMDIR=""; HAVE=""
for c in "$(command -v clamscan 2>/dev/null)" /usr/local/bin/clamscan /opt/local/bin/clamscan /opt/homebrew/bin/clamscan \
         "$STICK/Tools/Mac/clamav/bin/clamscan" "$STICK/Tools/Mac/clamav-legacy/bin/clamscan"; do
  [ -n "$c" ] && [ -x "$c" ] && safe_ "$c" || continue; HAVE=1
  if { "$c" --version; } >/dev/null 2>&1; then CLAM="$c"; CLAMDIR=$(dirname "$(dirname "$c")"); break; fi
done
DB="$STICK/Tools/clamav-db"
have_python && python3 "$STICK/ScanAndFix/extra-sigs.py" --stick "$STICK" --offline >/dev/null 2>&1 || true   # Apple's own malware rules (XProtect)
[ -n "$CLAM" ] && [ -d "$CLAMDIR/etc/certs" ] && export CVD_CERTS_DIR="$CLAMDIR/etc/certs"
if [ -z "$CLAM" ] && [ -n "$HAVE" ]; then
  say_ "  NOTE: virus scan skipped. The virus scanner on this stick needs a newer macOS than this Mac has ($(sw_vers -productVersion 2>/dev/null))."
  say_ "  Other ways to scan this Mac are in Guide/Old-Mac.md."
elif [ "$(( $(sysctl -n hw.memsize 2>/dev/null || echo 0) / 1048576 ))" -lt 6000 ] && [ "${UNBRICK_FULL_SCAN:-}" != 1 ]; then
  say_ "  skipped: the scanner needs over 1 GB of memory, which would bring a Mac with this little to a standstill. macOS's own scanner (XProtect) still runs."
elif [ -z "$CLAM" ]; then say_ "  skipped: the virus scanner is missing from the stick. Rebuild the stick or copy Tools/Mac/clamav onto it."
elif ! ls "$DB"/*.c[vl]d >/dev/null 2>&1; then
  warn "the virus scan could not run: the virus definitions are missing from the stick. Run prepare-mac.sh with internet to download them."
else
  ERRS="$QDIR/scan-errors.txt"; before=$(grep -c "FOUND:" "$REPORT" 2>/dev/null); num "$before" || before=0
  # A check looks where malware arrives and starts from, in minutes. A repair looks through everything.
  # Cloud folders are left out: just reading them would download every file in them.
  if [ "$MODE" = scan ]; then
    set -- "$USER_HOME/Downloads" "$USER_HOME/Desktop" "$USER_HOME/Library/LaunchAgents" /Library/LaunchAgents /Library/LaunchDaemons /Users/Shared
    say_ "  quick scan: Downloads, Desktop and programs that start by themselves (Repair scans everything)"
  else set -- "$USER_HOME" /Applications /Library; fi
  EXC=()
  for d in Desktop Documents Downloads; do
    d="$USER_HOME/$d"; [ -d "$d" ] || continue
    if ! ls "$d" >/dev/null 2>&1; then say_ "  NOT scanned: $(pretty "$d"). macOS keeps it private. Allow it in System Settings > Privacy & Security > Files and Folders, then scan again."
    # iCloud can keep Desktop and Documents online only: reading those files would download them all
    elif [ -n "$(limit 30 find "$d" -flags +dataless -print 2>/dev/null | head -1)" ]; then say_ "  NOT scanned: $(pretty "$d"). Some of its files are only in iCloud, and scanning would download them all."
    else continue; fi
    EXC=("${EXC[@]}" "--exclude-dir=^$(printf '%s' "$d" | sed 's/[][\.*^$+?(){}|]/\\&/g')(/|\$)")
  done
  $GENTLE "$CLAM" --database="$DB" -r -i --no-summary --exclude-dir=Quarantine --exclude-dir="Library/Mobile Documents" --exclude-dir="Library/CloudStorage" "${EXC[@]}" "$@" 2>"$ERRS" | { nf=0; while IFS= read -r line; do
    case "$line" in *" FOUND") ;; *) continue;; esac
    f="${line%: *}"; sig="${line##*: }"; sig="${sig% FOUND}"
    nf=$(( nf + 1 ))
    if [ "$nf" -gt 10 ] && [ "$MODE" != ask ]; then   # don't flood the report: the rest go in the details log
      echo "  FOUND: $sig in $(pretty "$f")" >>"$DETAILS"
      [ "$MODE" = auto ] && bash "$STICK/ScanAndFix/quarantine.sh" "$f" "$sig" "$QDIR" "$DETAILS" </dev/null >/dev/null
      continue; fi
    say_ "  FOUND: $sig in $(pretty "$f")"
    if [ "$TTY_OK" = yes ] && [ "$MODE" = ask ]; then bash "$STICK/ScanAndFix/quarantine.sh" "$f" "$sig" "$QDIR" "$REPORT" </dev/tty
    else bash "$STICK/ScanAndFix/quarantine.sh" "$f" "$sig" "$QDIR" "$REPORT" </dev/null; fi
  done
  [ "$nf" -gt 10 ] && [ "$MODE" != ask ] && say_ "  and $(( nf - 10 )) more, listed in $DETAILS"; true; }
  rc=${PIPESTATUS[0]}   # 0 nothing, 1 found, 2 some files or the whole scan failed, more: it was cut short
  after=$(grep -c "FOUND:" "$REPORT" 2>/dev/null); num "$after" || after=0
  if [ "$rc" -gt 1 ] && grep -qiE "Library not loaded:|^dyld|Bad CPU type|cannot execute" "$ERRS" 2>/dev/null; then
    warn "the virus scan could not run: the scanner on the stick doesn't work on this Mac. Update the stick with build.sh."
  elif [ "$rc" = 2 ] && grep -E "^ERROR: [^/]*$" "$ERRS" 2>/dev/null | grep -qi "memory"; then
    warn "the virus scan could not run: this Mac didn't have enough free memory. Close other apps and try again."
  elif [ "$rc" = 2 ] && grep -qE "^ERROR: [^/]*$" "$ERRS" 2>/dev/null; then   # problems with single files always name the file
    warn "the virus scan could not run: the virus definitions on the stick are damaged or too old. Run prepare-mac.sh with internet to refresh them."
  elif [ "$rc" -gt 2 ]; then warn "the virus scan stopped before it finished, so some files were not checked. Close other apps and scan again."
  elif [ "$after" -eq "$before" ]; then say_ "  nothing found in the places scanned"; fi
  grep -q "older than 7 days" "$ERRS" 2>/dev/null && say_ "  The virus definitions on the stick are over a week old. Use Prepare with internet to refresh them."
  skipped=$(grep -ciE "Permission denied|Operation not permitted|Can't open" "$ERRS" 2>/dev/null); num "$skipped" || skipped=0
  [ "$skipped" -gt 0 ] && say_ "  ($skipped files could not be read because macOS protects them. To scan everything, give Terminal Full Disk Access in System Settings > Privacy & Security.)"
fi

say_ ""; say_ "[Scam check] (remote control, hijacked web settings, planted certificates)"
if ! have_python; then say_ "  skipped: needs Python 3, which this Mac doesn't have yet."
else
  MODE="$MODE" python3 "$STICK/ScanAndFix/scamcheck.py" --stick "$STICK" 2>>"$DETAILS" | grep -v "^\[Scam check\]" | tee -a "$REPORT"
  [ "${PIPESTATUS[0]}" -le 1 ] || say_ "  the scam check could not finish"
fi
say_ ""; say_ "Done. Report saved to $REPORT"
if [ "$MODE" = ask ] && [ "$TTY_OK" = yes ]; then
  printf 'Ask an AI (Claude or ChatGPT) to help fix what was found? [y/N] '; a=""; read -r a </dev/tty
  case "$a" in [yY]*) bash "$STICK/ScanAndFix/ai-help.sh" "$REPORT" </dev/tty;; esac
fi
if [ "$TTY_OK" = yes ] && [ -t 1 ]; then printf 'Press Enter to close '; read -r _ </dev/tty; fi
exit 0
