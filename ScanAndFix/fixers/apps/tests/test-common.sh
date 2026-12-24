#!/bin/bash
# Tests for apps-common.sh (the safety net) with the Mac's own bash 3.2 or Linux bash. No root, no real system
# files: everything happens in a temporary folder. Run: /bin/bash tests/test-common.sh
HERE=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d "${TMPDIR:-/tmp}/apps-common.XXXXXX")
case "$(uname)" in Darwin) OS=mac;; *) OS=linux;; esac
STICK=$T/stick; mkdir -p "$STICK/Quarantine" "$STICK/Reports"
SELF_NAME=apps-test.sh
. "$HERE/apps-common.sh"
DLOG=$T/details.log; : >"$DLOG"; REPORT=""; MODE=auto
undo_os() { case "$1" in TESTFLAG) rm -f "$T/flag"; return 0;; *) return 1;; esac; }
PASS=0; FAIL=0
t() { if eval "$2"; then PASS=$((PASS+1)); echo "  pass: $1"; else FAIL=$((FAIL+1)); echo "  FAIL: $1"; fi; }

# a damaged plist / settings file, a folder, a file with spaces and odd characters
mkdir -p "$T/home/Library/Preferences" "$T/home/cache dir/sub"
printf '<?xml version="1.0"?><plist version="1.0"><dict><key>a</key><str' >"$T/home/Library/Preferences/com.apple.dock.plist"
chmod 600 "$T/home/Library/Preferences/com.apple.dock.plist"
echo data >"$T/home/cache dir/sub/x"
printf 'PATH=/usr/bin\nhttp_proxy="http://127.0.0.1:3999/"\n' >"$T/home/environment"
echo keep >"$T/home/we ird (1) [x].txt"
if [ $OS = mac ]; then t "the sample plist really is damaged" '! plutil -lint "$T/home/Library/Preferences/com.apple.dock.plist" >/dev/null 2>&1'; fi

case "$HOME" in /home/*|/Users/*)
t "tok turns the home folder into ~uid=N" '[ "$(tok "$HOME/Library/x y")" = "~uid=$(id -u)/Library/x y" ]'
t "untok turns it back" '[ "$(untok "~uid=$(id -u)/Library/x y")" = "$HOME/Library/x y" ]' ;; esac
t "system paths are left as they are" '[ "$(tok /etc/hosts)" = /etc/hosts ]'

ensure_run
t "run folder created" '[ -d "$RUN_DIR/files" ] && [ -f "$RUN_DIR/restore.log" ]'
mkdir -p "$RUN_DIR/files/1"                       # as if browsers.py had used slot 1 already
qmove "$T/home/Library/Preferences/com.apple.dock.plist"
t "qmove skips used slots" '[ -f "$RUN_DIR/files/2/com.apple.dock.plist" ]'
t "qmove moved the file away" '[ ! -e "$T/home/Library/Preferences/com.apple.dock.plist" ]'
qmove "$T/home/we ird (1) [x].txt"
t "odd file names are stored safely" '[ -f "$RUN_DIR/files/3/we_ird_(1)__x_.txt" ]'
qrename "$T/home/cache dir"
t "qrename renamed in place" '[ -d "$T/home/cache dir.unbrick-$STAMP" ] && [ ! -e "$T/home/cache dir" ]'
qedit_backup "$T/home/environment" && sed -i.x 's/^http_proxy/# off: http_proxy/' "$T/home/environment" && rm -f "$T/home/environment.x"
t "edited file saved first" 'grep -q "^http_proxy" "$RUN_DIR/$QREL"'
touch "$T/flag"; record TESTFLAG x
t "restore log lines are tab separated, 5 fields for MOVED" '[ "$(awk -F"\t" '"'"'$1=="MOVED"{print NF}'"'"' "$RUN_DIR/restore.log" | sort -u)" = 5 ]'
echo "new" >"$T/home/we ird (1) [x].txt"       # something new appeared where an old file was

do_undo "$RUN_ID" >"$T/undo.out"; rc=$?
t "undo succeeds" '[ $rc = 0 ] && grep -q "FIXED undo" "$T/undo.out"'
t "damaged plist back, same permissions" '[ -f "$T/home/Library/Preferences/com.apple.dock.plist" ] && [ "$(file_mode "$T/home/Library/Preferences/com.apple.dock.plist")" = 600 ]'
t "renamed folder back" '[ -f "$T/home/cache dir/sub/x" ] && [ ! -e "$T/home/cache dir.unbrick-$STAMP" ]'
t "edited file back" 'grep -q "^http_proxy" "$T/home/environment"'
t "newer file kept beside the restored one" '[ "$(cat "$T/home/we ird (1) [x].txt")" = keep ] && ls "$T/home/" | grep -q "unbrick-new"'
t "OS-specific undo ran" '[ ! -e "$T/flag" ]'
t "undo is not run twice" 'do_undo "$RUN_ID" | grep -q "already undone"'
t "undo last with nothing left says so" 'do_undo last | grep -q "no earlier run"'
t "bad run id refused" 'do_undo "../../etc" | grep -q "no earlier run"'

# two runs in the same second get different folders
R1=$RUN_ID; RUN_DIR=""; ensure_run
t "second run in the same second gets its own folder" '[ "$RUN_ID" != "$R1" ] && [ -d "$RUN_DIR" ]'

# read-only stick: no change, plain message
RUN_DIR=""; chmod 500 "$STICK/Quarantine/apps"; STAMP=19990101-000000
out=$(need_run demo)
[ "$(id -u)" = 0 ] || t "read-only stick refuses with a plain line" 'echo "$out" | grep -q "stick can.t be written to"'
chmod 700 "$STICK/Quarantine/apps"
# tmo stops a hung command
tmo 2 sleep 10; rc=$?
t "tmo stops a hung command" '[ $rc -ne 0 ]'

# ---- adversarial cases (found by the adversarial review)
STAMP=20000101-000001; RUN_DIR=""; RUN_N=0; ensure_run; RUN_ID3=$RUN_ID
# a folder moved to "another disk" (the stick): copied to .part first, permissions inside kept for undo
same_disk() { return 1; }
mkdir -p "$T/home/prof/Ext/a"; echo secret >"$T/home/prof/Ext/a/k"; chmod 600 "$T/home/prof/Ext/a/k"; chmod 750 "$T/home/prof/Ext/a"
qmove "$T/home/prof/Ext"
t "cross-disk move: original gone, complete copy on the stick, no .part left" '[ ! -e "$T/home/prof/Ext" ] && [ -f "$RUN_DIR/files/1/Ext/a/k" ] && [ ! -e "$RUN_DIR/files/1/Ext.part" ]'
t "permissions inside the folder written down" 'grep -q "^a/k	600	" "$RUN_DIR/files/1/.unbrick-modes"'
chmod 644 "$RUN_DIR/files/1/Ext/a/k"; chmod 755 "$RUN_DIR/files/1/Ext/a"      # what an exFAT stick hands back
# a move that was cut short: only a half copy (.part) exists and the original is intact
mkdir -p "$T/home/prof/Big/x"; echo whole >"$T/home/prof/Big/x/f"
next_slot; record MOVED "$T/home/prof/Big" "files/$RUN_N/Big" "" ""; mkdir -p "$RUN_DIR/files/$RUN_N/Big.part/x"
# undo that fails once: the counter line must run exactly once across two undo runs
undo_os() { case "$1" in COUNT) echo x >>"$T/count"; return 0;; FAILONCE) [ -f "$T/failed" ] && return 0; touch "$T/failed"; return 1;; *) return 1;; esac; }
record COUNT; record FAILONCE
out=$(do_undo "$RUN_ID3")
t "a failed undo step is reported and the run is not marked done" 'echo "$out" | grep -q "run the same undo again" && [ ! -f "$RUN_DIR/UNDONE" ]'
out=$(do_undo "$RUN_ID3")
t "undo again finishes only what was left" 'echo "$out" | grep -q "FIXED undo" && [ "$(grep -c . "$T/count")" = 1 ]'
t "half copy (.part) never put back over the intact original" '[ "$(cat "$T/home/prof/Big/x/f")" = whole ] && ! ls "$T/home/prof" | grep -q unbrick-new'
t "folder back with the permissions it had inside" '[ "$(file_mode "$T/home/prof/Ext/a/k")" = 600 ] && [ "$(file_mode "$T/home/prof/Ext/a")" = 750 ]'
# the restore log can't be written (stick full): no change is made without it
STAMP=20000101-000002; RUN_DIR=""; NO_WRITE=""; ensure_run; chmod 444 "$RUN_DIR/restore.log"
mkdir -p "$T/home/idx"; out=$(qrename "$T/home/idx"; echo "rc=$?")
[ "$(id -u)" = 0 ] || t "no change without an undo record" '[ -d "$T/home/idx" ] && echo "$out" | grep -q "rc=1" && echo "$out" | grep -q "stick filled up"'
chmod 644 "$RUN_DIR/restore.log"
# report file that can't be created: no error text leaks
out=$( { REPORT="$T/nope/x.txt"; _ln "  OK test: line"; } 2>&1 )
t "an unwritable report never leaks an error" '[ "$out" = "  OK test: line" ]'
ONLY="printers,bogus"; FORCE=""; out=$(check_area_names "printers audio")
t "unknown area names are named plainly" 'echo "$out" | grep -q "unknown area name(s) ignored: bogus"'

summary >/dev/null
rm -rf "$T"
echo "RESULT: $PASS passed, $FAIL failed"
[ $FAIL -eq 0 ]
