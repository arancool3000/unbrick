# Unbrick apps fixer: shared helpers for apps-mac.sh and apps-linux.sh. Sourced, not run.
# bash 3.2 compatible (Mac): no associative arrays, no ${x,,}, no mapfile.
#
# Output lines (what the app and the report read):
#   "  OK <area>: ..."            checked, nothing wrong
#   "  FOUND <area>: ..."         a problem was detected
#   "  HH:MM:SS FIXED <area>: ..." fixed and verified
#   "  WARNING: <area>: ..."      still needs the person (one plain sentence on what to do)
#   "  SKIPPED <area>: ..."       could not check here (missing tool, not used on this computer)
#   "  UNDO: ..."                 the one command that puts every change of this run back
#   "  APPS-SUMMARY: found N, fixed N, needs you N"
#
# Safety net: nothing is deleted. Files are moved into Quarantine/apps/<run>/files/N/ and every change
# (moved file, service switched off, setting changed) is written to Quarantine/apps/<run>/restore.log
# BEFORE it is made, so "undo" can put it back even after a crash. Home folders are written as ~uid=N
# so no user names end up in logs.

APPS_FOUND=0; APPS_FIXED=0; APPS_LEFT=0
RUN_DIR=""; RUN_ID=""; RUN_N=0
STAMP=$(date +%Y%m%d-%H%M%S)
STUCK_MIN=${APPS_STUCK_MIN:-30}

_ln() { echo "$*"; [ -n "$REPORT" ] && echo "$*" >>"$REPORT" 2>/dev/null; return 0; }
ok()      { _ln "  OK $1: $2"; }
found()   { APPS_FOUND=$((APPS_FOUND+1)); _ln "  FOUND $1: $2"; }
fixed()   { APPS_FIXED=$((APPS_FIXED+1)); _ln "  $(date +%H:%M:%S) FIXED $1: $2"; }
warn()    { APPS_LEFT=$((APPS_LEFT+1)); _ln "  WARNING: $1: $2"; }
skipped() { _ln "  SKIPPED $1: $2"; }
have()    { command -v "$1" >/dev/null 2>&1; }

# area selection: ONLY="a,b" limits the run, FORCE="a,b" runs the fix even when nothing was detected
want()   { [ -z "$ONLY" ] && return 0; case ",$ONLY," in *",$1,"*) return 0;; esac; return 1; }
forced() { case ",$FORCE," in *",$1,"*|*",all,"*) return 0;; esac; return 1; }

# may_fix <area> <question>: auto -> yes, scan -> no, ask -> ask on the terminal (no terminal -> no)
may_fix() {
  case "$MODE" in
    auto) return 0 ;;
    scan) return 1 ;;
  esac
  local a=""
  if [ -r /dev/tty ] && [ -w /dev/tty ]; then
    printf '  %s [y/N] ' "$2" >/dev/tty 2>/dev/null; read -r a </dev/tty 2>/dev/null || a=""
  fi
  case "$a" in y|Y|yes|YES|Yes) return 0;; esac
  skipped "$1" "left as it is (you said no, or there was no one to ask)"
  return 1
}

# quiet runner with a time limit; stderr goes to the details log, never to the screen
DLOG=/dev/null
q() { "$@" 2>>"$DLOG"; }
tmo() {  # tmo SECONDS cmd...  (no coreutils timeout on a Mac)
  local s=$1; shift
  if have timeout; then timeout "$s" "$@" 2>>"$DLOG"; return $?; fi
  ( "$@" 2>>"$DLOG" ) & local p=$!
  ( sleep "$s"; kill -9 $p 2>/dev/null ) >/dev/null 2>&1 & local w=$!
  wait $p 2>/dev/null; local rc=$?
  kill $w 2>/dev/null; wait $w 2>/dev/null
  return $rc
}

# ---------------------------------------------------------------- run folder and restore log

file_uid() { if [ "$OS" = mac ]; then stat -f %u "$1" 2>/dev/null; else stat -c %u "$1" 2>/dev/null; fi; }
file_own() { if [ "$OS" = mac ]; then stat -f '%u:%g' "$1" 2>/dev/null; else stat -c '%u:%g' "$1" 2>/dev/null; fi; }
file_mode() { if [ "$OS" = mac ]; then stat -f '%Lp' "$1" 2>/dev/null; else stat -c '%a' "$1" 2>/dev/null; fi; }

home_of_uid() {
  local u=$1 n h
  if [ "$OS" = mac ]; then
    n=$(id -un "$u" 2>/dev/null) || return 1
    h=$(dscl . -read "/Users/$n" NFSHomeDirectory 2>/dev/null | awk '{print $2}')
  else
    h=$(getent passwd "$u" 2>/dev/null | cut -d: -f6)
  fi
  [ -n "$h" ] && [ -d "$h" ] && echo "$h"
}

tok() {  # /home/name/x -> ~uid=1000/x
  local p=$1 top home u
  case "$p" in
    /home/*|/Users/*)
      top=$(echo "$p" | cut -d/ -f2); home=/$top/$(echo "$p" | cut -d/ -f3)
      u=$(file_uid "$home")
      if [ -n "$u" ]; then echo "~uid=$u${p#$home}"; return; fi ;;
  esac
  echo "$p"
}
untok() {
  case "$1" in
    "~uid="*) local rest=${1#\~uid=} u h; u=${rest%%/*}; h=$(home_of_uid "$u") || return 1
              case "$rest" in */*) echo "$h/${rest#*/}";; *) echo "$h";; esac ;;
    *) echo "$1" ;;
  esac
}

ensure_run() {  # creates Quarantine/apps/<os>-<stamp>/ on the first change; fails if the stick is read-only
  [ -n "$RUN_DIR" ] && return 0
  RUN_ID="$OS-$STAMP"; local k=1
  while [ -e "$STICK/Quarantine/apps/$RUN_ID" ]; do k=$((k+1)); RUN_ID="$OS-$STAMP-$k"; done   # two runs in one second
  RUN_DIR="$STICK/Quarantine/apps/$RUN_ID"
  if ! mkdir -p "$RUN_DIR/files" 2>/dev/null || ! : >>"$RUN_DIR/restore.log" 2>/dev/null; then
    RUN_DIR=""; return 1
  fi
  return 0
}
need_run() { ensure_run && return 0; warn "$1" "the stick can't be written to, so nothing was changed (there is nowhere to keep the backup)."; return 1; }

record() {  # record TYPE field...  (tab separated, written before the change is made)
  local IFS='	'; echo "$*" >>"$RUN_DIR/restore.log"
}

next_slot() {  # next unused files/N folder (browsers.py writes into the same run folder)
  RUN_N=$((RUN_N+1)); while [ -e "$RUN_DIR/files/$RUN_N" ]; do RUN_N=$((RUN_N+1)); done
}

qmove() {  # qmove PATH -> moved into the run folder, logged; prints nothing; 0 on success
  local p=$1 b rel own mode
  [ -e "$p" ] || [ -L "$p" ] || return 1
  case "$p" in *"	"*|*"
"*) return 1;; esac
  next_slot; b=$(basename "$p" | tr -c 'A-Za-z0-9._()\n-' '_' | cut -c1-60)
  rel="files/$RUN_N/$b"
  own=$(file_own "$p"); mode=$(file_mode "$p")
  mkdir -p "$RUN_DIR/files/$RUN_N" 2>/dev/null || return 1
  record MOVED "$(tok "$p")" "$rel" "${own:-0:0}" "${mode:-644}"
  mv "$p" "$RUN_DIR/$rel" 2>>"$DLOG" && return 0
  # a cross-device move that failed half way: put back what we can
  [ -e "$RUN_DIR/$rel" ] && [ ! -e "$p" ] && return 0
  return 1
}

qcopy() {  # qcopy PATH -> copied (backup only); sets QREL to the copy's path inside the run folder
  local p=$1
  next_slot; QREL="files/$RUN_N/$(basename "$p" | tr -c 'A-Za-z0-9._()\n-' '_' | cut -c1-60)"
  mkdir -p "$RUN_DIR/files/$RUN_N" 2>/dev/null && cp -Rp "$p" "$RUN_DIR/$QREL" 2>>"$DLOG" || return 1
  record BACKUP "$(tok "$p")" "$QREL"
}

qedit_backup() {  # before editing a file in place: copy it and log FILE_EDIT so undo copies it back
  qcopy "$1" || return 1
  record FILE_EDIT "$(tok "$1")" "$QREL" "$(file_own "$1")" "$(file_mode "$1")"
}

qrename() {  # big caches: renamed in place (same disk, instant) instead of copied to the stick
  local p=$1 new="$1.unbrick-$STAMP"
  [ -e "$p" ] || return 1
  record RENAMED "$(tok "$p")" "$(tok "$new")"
  mv "$p" "$new" 2>>"$DLOG"
}

undo_hint() {
  [ -n "$RUN_DIR" ] && [ -s "$RUN_DIR/restore.log" ] || return 0
  _ln "  UNDO: to put back every change from this run: bash \"ScanAndFix/fixers/apps/$SELF_NAME\" undo $RUN_ID"
}

summary() {
  _ln "  APPS-SUMMARY: found $APPS_FOUND, fixed $APPS_FIXED, needs you $APPS_LEFT"
  if [ "$DLOG" != /dev/null ] && [ -f "$DLOG" ]; then   # no user names in the details log
    sed -E 's#/(Users|home)/[^/ :]+#~#g' "$DLOG" >"$DLOG.tmp" 2>/dev/null && mv "$DLOG.tmp" "$DLOG" 2>/dev/null
  fi
}

reverse_lines() { awk '{l[NR]=$0} END{for(i=NR;i>0;i--) print l[i]}' "$1"; }

do_undo() {  # do_undo [last|<run id>]
  local id=${1:-last} dir base t a b c d n=0 bad=0
  base="$STICK/Quarantine/apps"
  if [ "$id" = last ]; then
    id=$(ls -1 "$base" 2>/dev/null | grep "^$OS-[0-9]\{8\}-[0-9]\{6\}\(-[0-9]*\)\{0,1\}$" | while read -r x; do [ -f "$base/$x/UNDONE" ] || echo "$x"; done | sort -t- -k2,3 -k4n | tail -1)
  fi
  case "$id" in *[!A-Za-z0-9-]*|"") _ln "  WARNING: undo: there is no earlier run to undo."; return 2;; esac
  dir="$base/$id"
  if [ ! -f "$dir/restore.log" ]; then _ln "  WARNING: undo: run $id was not found on this stick."; return 2; fi
  if [ -f "$dir/UNDONE" ]; then _ln "  OK undo: run $id was already undone."; return 0; fi
  local bad0
  while IFS='	' read -r t a b c d; do
    bad0=$bad
    case "$t" in
      MOVED)
        local dst; dst=$(untok "$a") || { bad=$((bad+1)); continue; }
        if [ ! -e "$dir/$b" ] && [ ! -L "$dir/$b" ]; then continue; fi
        if [ -e "$dst" ] || [ -L "$dst" ]; then  # something new is there now: keep both
          mv "$dst" "$dst.unbrick-new-$STAMP" 2>>"$DLOG"
        fi
        mkdir -p "$(dirname "$dst")" 2>>"$DLOG"
        if mv "$dir/$b" "$dst" 2>>"$DLOG"; then
          [ -n "$c" ] && chown -R "$c" "$dst" 2>>"$DLOG"
          [ -n "$d" ] && [ ! -d "$dst" ] && chmod "$d" "$dst" 2>>"$DLOG"
          n=$((n+1))
        else bad=$((bad+1)); fi ;;
      BACKUP|NOTE|"") : ;;
      FILE_EDIT)
        local dst; dst=$(untok "$a") || { bad=$((bad+1)); continue; }
        if [ -f "$dir/$b" ] && cp -p "$dir/$b" "$dst" 2>>"$DLOG"; then
          [ -n "$c" ] && chown "$c" "$dst" 2>>"$DLOG"; [ -n "$d" ] && chmod "$d" "$dst" 2>>"$DLOG"; n=$((n+1))
        else bad=$((bad+1)); fi ;;
      RENAMED)
        local o nw; o=$(untok "$a") && nw=$(untok "$b") || { bad=$((bad+1)); continue; }
        [ -e "$nw" ] || continue
        [ -e "$o" ] && mv "$o" "$o.unbrick-new-$STAMP" 2>>"$DLOG"
        if mv "$nw" "$o" 2>>"$DLOG"; then n=$((n+1)); else bad=$((bad+1)); fi ;;
      CREATED)  # a file this run made: moved into the run folder (never deleted)
        local cp_; cp_=$(untok "$a") || { bad=$((bad+1)); continue; }
        [ -e "$cp_" ] || continue
        mkdir -p "$dir/created" 2>/dev/null
        if mv "$cp_" "$dir/created/$(basename "$cp_").$n" 2>>"$DLOG"; then n=$((n+1)); else bad=$((bad+1)); fi ;;
      DEFAULTS)  # Safari settings exported with `defaults export`
        local dom; dom=$(untok "$b") || { bad=$((bad+1)); continue; }
        if sudo -u "#$a" defaults import "$dom" "$dir/$c" 2>>"$DLOG" || defaults import "$dom" "$dir/$c" 2>>"$DLOG"; then n=$((n+1)); else bad=$((bad+1)); fi ;;
      *)
        if undo_os "$t" "$a" "$b" "$c" "$d" "$dir"; then n=$((n+1)); else bad=$((bad+1)); fi ;;
    esac
    [ $bad -ne $bad0 ] && echo "undo could not reverse: $t $a" >>"$DLOG"
  done <<EOF
$(reverse_lines "$dir/restore.log")
EOF
  [ "$OS" = mac ] && killall cfprefsd 2>/dev/null
  date >"$dir/UNDONE" 2>/dev/null
  if [ $bad -eq 0 ]; then _ln "  $(date +%H:%M:%S) FIXED undo: run $id put back ($n change(s) reversed)."; return 0; fi
  _ln "  WARNING: undo: $n change(s) reversed, $bad could not be (the files are still in Quarantine/apps/$id)."
  return 2
}

# ---------------------------------------------------------------- internet time (for the clock check)

http_epoch() {  # prints the UTC time from a web server's Date header, or nothing when offline
  local d
  have curl || return 1
  d=$(curl -sI --max-time 6 "$1" 2>/dev/null | tr -d '\r' | awk 'tolower($1)=="date:"{ $1=""; sub(/^ /,""); print; exit }')
  [ -n "$d" ] || return 1
  if [ "$OS" = mac ]; then LC_ALL=C date -j -u -f "%a, %d %b %Y %T GMT" "$d" +%s 2>/dev/null
  else LC_ALL=C date -u -d "$d" +%s 2>/dev/null; fi
}
abs() { [ "$1" -lt 0 ] && echo $((-$1)) || echo "$1"; }

# ---------------------------------------------------------------- printers (CUPS on Mac and Linux)

SPOOL=/var/spool/cups; [ -d /private/var/spool/cups ] && SPOOL=/private/var/spool/cups

cups_running() { LC_ALL=C lpstat -r 2>/dev/null | grep -q "is running"; }
stuck_jobs() {  # prints "jobid printer" for jobs waiting longer than STUCK_MIN minutes
  local line id pr cf age now
  now=$(date +%s)
  LC_ALL=C lpstat -W not-completed -o 2>/dev/null | while read -r line; do
    id=${line%% *}; id=${id##*-}; pr=${line%% *}; pr=${pr%-*}
    case "$id" in *[!0-9]*|"") continue;; esac
    cf="$SPOOL/d$(printf '%05d' "$id")-001"; [ -f "$cf" ] || cf="$SPOOL/c$(printf '%05d' "$id")"
    [ -f "$cf" ] || continue
    if [ "$OS" = mac ]; then age=$(stat -f %m "$cf" 2>/dev/null); else age=$(stat -c %Y "$cf" 2>/dev/null); fi
    [ -n "$age" ] || continue
    [ $(( (now-age)/60 )) -ge "$STUCK_MIN" ] && echo "$id $pr"
  done
}
disabled_printers() { LC_ALL=C lpstat -p 2>/dev/null | awk '$1=="printer" && /disabled/ {print $2}'; }

check_printers() {
  want printers || return 0
  if ! have lpstat; then skipped printers "no printing system installed here"; return 0; fi
  local restart_cmd=$1 jobs dis n=0 m=0 id pr f rel
  if ! cups_running; then
    found printers "the print service (CUPS) is not running"
    if may_fix printers "Restart the print service?"; then
      eval "$restart_cmd" >/dev/null 2>>"$DLOG"; sleep 2
      if cups_running; then fixed printers "print service restarted"; else warn printers "the print service won't start. Restart the computer and try again."; return 0; fi
    else return 0; fi
  fi
  dis=$(disabled_printers)
  jobs=$(stuck_jobs)
  if [ -z "$dis" ] && [ -z "$jobs" ] && ! forced printers; then
    ok printers "print service running, no stuck print jobs, no paused printers"; return 0
  fi
  [ -n "$jobs" ] && found printers "$(echo "$jobs" | grep -c .) print job(s) stuck for more than $STUCK_MIN minutes"
  [ -n "$dis" ] && found printers "$(echo "$dis" | grep -c .) printer(s) paused after an error"
  may_fix printers "Clear the stuck print queue (jobs are saved so they can be printed again)?" || return 0
  need_run printers || return 0
  if [ -n "$jobs" ]; then
    while read -r id pr; do
      [ -n "$id" ] || continue
      for f in "$SPOOL"/d$(printf '%05d' "$id")-*; do
        [ -f "$f" ] || continue
        qcopy "$f" && record PRINTJOB "$pr" "$QREL"
      done
      q cancel "$id" >/dev/null
    done <<EOF2
$jobs
EOF2
    n=$(echo "$jobs" | grep -c .)
  fi
  if [ -n "$dis" ]; then
    for pr in $dis; do record CUPS_DISABLE "$pr"; q cupsenable "$pr" && m=$((m+1)); done
  fi
  eval "$restart_cmd" >/dev/null 2>>"$DLOG"; sleep 2
  if cups_running && [ -z "$(stuck_jobs)" ] && [ -z "$(disabled_printers)" ]; then
    fixed printers "print queue cleared ($n job(s) saved on the stick, undo prints them again), $m printer(s) resumed, print service restarted"
  else
    warn printers "the queue is still not moving. Turn the printer off and on, check its cable or Wi-Fi, then print a test page."
  fi
}

undo_cups() {  # shared by both OS scripts: returns 0 when the type was handled
  case "$1" in
    PRINTJOB) [ -f "$6/$3" ] && q lp -d "$2" -o raw "$6/$3" >/dev/null ;;
    CUPS_DISABLE) q cupsdisable "$2" ;;
    *) return 3 ;;
  esac
}
