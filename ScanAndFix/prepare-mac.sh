#!/bin/bash
# Prepare this Mac while it is HEALTHY, so a later problem is easier to undo.   bash prepare-mac.sh
# (Works with the bash that ships with macOS. Run it with admin rights to include every user account.)
# Stores on the stick, under Prepared/<computer>/:
#   1. reference files for unlocking ransomware (canary.py; originals go to Vault/ on the stick)
#   2. fresh virus definitions (Tools/clamav-db)
#   3. a list of installed apps (name, version, who signed it) and installer packages
#   4. a list of login items and background programs, so a later scan can point out anything new
# Nothing on this Mac is changed except the reference files that canary.py puts in Documents, Desktop and Pictures.
# Raw errors never reach the screen: they go to Prepared/<computer>/details.log.

STICK="$(cd "$(dirname "$0")/.." 2>/dev/null && pwd)"
PHOST=$(hostname -s 2>/dev/null || echo Mac)       # same name canary.py and the Mac scan use
PHOST=$(printf '%s' "$PHOST" | tr -c 'A-Za-z0-9._-' '_')
P="$STICK/Prepared/$PHOST"
if ! mkdir -p "$P" 2>/dev/null || ! : >>"$P/details.log" 2>/dev/null; then
  echo "Could not write to the stick (it may be full, read-only or unplugged). Free some space on it and try again."
  exit 1
fi
LOG="$P/details.log"
echo "=== $(date) ===" >>"$LOG"
exec 2>>"$LOG"

say_() { echo "$*"; }
num() { case "$1" in ''|*[!0-9]*) return 1;; *) return 0;; esac; }
IS_ROOT=no; [ "$(id -u)" = 0 ] && IS_ROOT=yes
if [ "$IS_ROOT" = yes ]; then
  TUSER="${SUDO_USER:-}"
  if [ -z "$TUSER" ] || [ "$TUSER" = root ]; then TUSER=$(stat -f %Su /dev/console 2>/dev/null); fi
  case "$TUSER" in ""|root|_*) TUSER="";; esac
else TUSER=$(id -un 2>/dev/null); fi
USER_HOME="${UNBRICK_HOME:-}"      # the app says whose Mac it is
[ -d "$USER_HOME" ] || { [ -n "$TUSER" ] && USER_HOME=$(dscl . -read "/Users/$TUSER" NFSHomeDirectory 2>/dev/null | sed -e 's/^NFSHomeDirectory://' -e 's/^ *//' | grep . | head -1); }
[ -d "$USER_HOME" ] || USER_HOME="$HOME"
export UNBRICK_HOME="$USER_HOME"
pretty() { local p="$1"; case "$p" in "$USER_HOME"/*) p="~${p#"$USER_HOME"}";; esac; printf '%s' "$p"; }
have_python() {   # sets PY3. /usr/bin/python3 is only a stub until Apple's developer tools are installed
  local p; p=$(command -v python3) || return 1
  # with admin rights, never run a Python that the person's other programs could have changed (Homebrew's, or one in the home folder)
  if [ "$IS_ROOT" = yes ]; then case "$p" in /opt/*|/usr/local/*|"$USER_HOME"/*) p=/usr/bin/python3;; esac; fi
  if [ "$p" = /usr/bin/python3 ]; then xcode-select -p >/dev/null 2>&1 || return 1; fi
  PY3="$p"
}
limit() {         # limit SECONDS command...: give up on a command that hangs
  local s=$1; shift
  if command -v perl >/dev/null; then perl -e 'alarm shift @ARGV; exec @ARGV or exit 127' "$s" "$@"; else "$@"; fi
}
MISSED=""; missed() { MISSED="$MISSED${MISSED:+ and }$1"; }      # for the last line: what this run could not prepare
online() { curl -sI --max-time 6 https://database.clamav.net >/dev/null 2>&1 || curl -sI --max-time 6 https://www.apple.com >/dev/null 2>&1; }
sig_of() {        # apple | unsigned | adhoc | missing | unknown | dev:<who signed it>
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
[ "$IS_ROOT" = yes ] || say_ "Note: running without admin rights, so only your own account is prepared."

# ---------- 1. reference files ----------
say_ "[1/4] Reference files for unlocking ransomware"
if ! have_python; then
  missed "the reference files"; say_ "  skipped: needs Python 3. Install Apple's command line tools (open Terminal, type: xcode-select --install) and run this again."
else
  OUT=$("$PY3" -I "$STICK/ScanAndFix/canary.py" "$STICK" 2>>"$LOG"); rc=$?
  [ -n "$OUT" ] && printf '%s\n' "$OUT" | sed -e "s#$USER_HOME#~#g"
  if [ "$rc" -ne 0 ]; then
    missed "some reference files"
    if tail -5 "$LOG" | grep -qiE "PermissionError|Operation not permitted"; then
      say_ "  could not place every reference file: macOS blocked access to Documents, Desktop or Pictures. Allow Terminal in System Settings > Privacy & Security > Files and Folders, then run this again."
    elif tail -5 "$LOG" | grep -qiE "No space left"; then
      say_ "  could not save the reference files: the stick or the Mac is full. Free some space and run this again."
    else say_ "  could not finish the reference files (details in the log on the stick). Everything else carries on."; fi
  fi
fi

# ---------- 2. virus definitions ----------
say_ "[2/4] Virus definitions"
DB="$STICK/Tools/clamav-db"
FC=""
for c in "$STICK/Tools/Mac/clamav/bin/freshclam" "$STICK/Tools/Mac/clamav-legacy/bin/freshclam" "$(command -v freshclam 2>/dev/null)"; do
  [ -n "$c" ] && [ -x "$c" ] && { "$c" --version; } >/dev/null 2>&1 && { FC="$c"; break; }   # the newer copy doesn't start on macOS 10.15 or 11
done
if [ -z "$FC" ]; then missed "the virus definitions"; say_ "  skipped: the stick has no virus-definition updater that works on this Mac. Update the stick with internet on: in the app, Settings > Check the stick > Update."
elif ! online; then missed "the virus definitions"; say_ "  skipped: needs the internet. Connect to Wi-Fi and run this again."
elif ! mkdir -p "$DB" 2>/dev/null; then missed "the virus definitions"; say_ "  could not write the definitions to the stick (full or read-only?)."
else
  FCDIR=$(dirname "$(dirname "$FC")"); [ -d "$FCDIR/etc/certs" ] && export CVD_CERTS_DIR="$FCDIR/etc/certs"
  CONF=$(mktemp "${TMPDIR:-/tmp}/unbrick-fc.XXXXXX" 2>/dev/null)
  if [ -z "$CONF" ]; then missed "the virus definitions"; say_ "  could not start the updater (no room for a temporary file on this Mac)."
  else
    { printf 'DatabaseDirectory %s\n' "$DB"; printf 'DatabaseMirror database.clamav.net\n'
      printf 'DatabaseOwner %s\n' "$(id -un)"; printf 'ConnectTimeout 30\n'; } >"$CONF"
    FCLOG="$P/freshclam.log"
    ls "$DB"/main.c[vl]d >/dev/null 2>&1 || say_ "  downloading them for the first time: a few hundred MB, so this can take several minutes"
    limit 3600 "$FC" --config-file="$CONF" --stdout >"$FCLOG" 2>&1; rc=$?
    cat "$FCLOG" >>"$LOG"; rm -f "$CONF"
    if grep -qiE "cool-down|error code 429|rate limit|too many" "$FCLOG"; then missed "the newest virus definitions"; say_ "  the virus-definition server asked us to wait. Try again in a few hours; the scan still uses any definitions already on the stick."
    elif { [ "$rc" -eq 0 ] || [ "$rc" -eq 1 ]; } && ls "$DB"/*.c[vl]d >/dev/null 2>&1; then
      if grep -qi "updated" "$FCLOG"; then say_ "  virus definitions updated on the stick"; else say_ "  virus definitions already up to date"; fi
    elif grep -qiE "can't resolve|can't connect|timeout|timed out|no servers" "$FCLOG"; then missed "the virus definitions"; say_ "  could not reach the virus-definition server. Check the internet connection and run this again."
    elif grep -qiE "can't create|permission|read-only|no space" "$FCLOG"; then missed "the virus definitions"; say_ "  could not save the definitions to the stick (full or read-only?). Free some space and run this again."
    else missed "the virus definitions"; say_ "  could not update the virus definitions (details in Prepared/$PHOST/details.log). The scan still uses any already on the stick."; fi
    rm -f "$FCLOG"
  fi
fi
# extra fingerprints on top of ClamAV's own (Apple XProtect rules on a Mac; MalwareBazaar with a free abuse.ch key)
have_python && "$PY3" "$STICK/ScanAndFix/extra-sigs.py" --stick "$STICK" >>"$LOG" 2>&1

# ---------- 3. installed apps ----------
say_ "[3/4] Installed apps (looks at who made each one, so give it a minute)"
PB=/usr/libexec/PlistBuddy
APPS="$P/installed-apps.txt"
{
  echo "# Installed apps on this Mac, $(date '+%F %T'). Columns: app, version, bundle id, signed by"
  for a in /Applications/*.app /Applications/*/*.app "$USER_HOME/Applications"/*.app; do
    [ -d "$a" ] || continue
    ver=$("$PB" -c "Print :CFBundleShortVersionString" "$a/Contents/Info.plist" 2>/dev/null)
    bid=$("$PB" -c "Print :CFBundleIdentifier" "$a/Contents/Info.plist" 2>/dev/null)
    s=$(sig_of "$a"); case "$s" in dev:*) s="${s#dev:}";; esac
    printf '%s\t%s\t%s\t%s\n' "$(pretty "$a")" "${ver:-?}" "${bid:-?}" "$s"
  done
} >"$APPS" 2>>"$LOG"
n_apps=$(grep -vc '^#' "$APPS" 2>/dev/null); num "$n_apps" || n_apps=0
say_ "  $n_apps apps listed"
pkgutil --pkgs >"$P/installed-packages.txt" 2>>"$LOG" && say_ "  $(wc -l <"$P/installed-packages.txt" | tr -d ' ') installer packages listed"
if [ "$IS_ROOT" = no ] && command -v brew >/dev/null; then
  limit 60 brew list --versions >"$P/homebrew-packages.txt" 2>>"$LOG" && say_ "  $(wc -l <"$P/homebrew-packages.txt" | tr -d ' ') Homebrew packages listed"
fi

# ---------- 4. login items and background programs ----------
say_ "[4/4] Login items and background programs"
ITEMS="$P/startup-items.txt"; PATHS="$P/startup-paths.txt"
TMPP=$(mktemp "${TMPDIR:-/tmp}/unbrick-sp.XXXXXX" 2>/dev/null || echo "$P/.startup-paths.tmp")
{
  echo "# Things that start automatically on this Mac, $(date '+%F %T'). Columns: kind, file, program, signed by"
  for dir in "$USER_HOME/Library/LaunchAgents" /Library/LaunchAgents /Library/LaunchDaemons; do
    [ -d "$dir" ] || continue
    for f in "$dir"/*.plist; do
      [ -f "$f" ] || continue
      case "$(basename "$f")" in com.apple.*) continue;; esac
      prog=$("$PB" -c "Print :Program" "$f" 2>/dev/null)
      [ -z "$prog" ] && prog=$("$PB" -c "Print :ProgramArguments:0" "$f" 2>/dev/null)
      s="-"; [ -n "$prog" ] && s=$(sig_of "$prog"); case "$s" in dev:*) s="${s#dev:}";; esac
      case "$dir" in */LaunchDaemons) k=daemon;; *) k=agent;; esac
      printf '%s\t%s\t%s\t%s\n' "$k" "$(pretty "$f")" "$(pretty "${prog:--}")" "$s"
      echo "$f" >>"$TMPP"
    done
  done
  if [ "$(id -u)" = 0 ] && command -v sfltool >/dev/null; then   # without admin rights it pops up a password box
    limit 60 sfltool dumpbtm 2>/dev/null | awk '
      /^ #[0-9]+:$/ { if (t ~ /login item/ && u != "" && u != "(null)") print u; t=""; u="" }
      /^ +Type: /   { sub(/^ +Type: /,""); t=$0 }
      /^ +URL: /    { sub(/^ +URL: /,""); u=$0 }
      END           { if (t ~ /login item/ && u != "" && u != "(null)") print u }' | sort -u |
    while IFS= read -r url; do
      p="${url#file://}"; p="${p%/}"; p=$(printf '%b' "${p//%/\\x}")     # %20, %C3%A9... back into letters
      case "$p" in /*) ;; *) continue;; esac                         # a helper inside an app already listed
      s=$(sig_of "$p"); case "$s" in dev:*) s="${s#dev:}";; esac
      printf 'login item\t%s\t%s\t%s\n' "$(pretty "$p")" "$(pretty "$p")" "$s"
      echo "$p" >>"$TMPP"
    done
  fi
} >"$ITEMS" 2>>"$LOG"
sort -u "$TMPP" >"$PATHS" 2>>"$LOG"; rm -f "$TMPP"
n_items=$(grep -vc '^#' "$ITEMS" 2>/dev/null); num "$n_items" || n_items=0
say_ "  $n_items items listed. Later scans will point out anything added after today."

date '+%F %T' >"$P/prepared-on.txt" 2>>"$LOG"
size=$(du -sh "$P" 2>/dev/null | cut -f1)
say_ ""; say_ "Stored on the stick: $(printf "%s" "${size:-?}" | tr -d " ")B in Prepared/$PHOST"
if [ -z "$MISSED" ]; then say_ "Result: this Mac is prepared. Nothing more to do; run it again after big changes, like new apps."
else say_ "Result: this Mac is prepared, except for $MISSED. Do this next: read the reason above, then run this again."; fi
exit 0
