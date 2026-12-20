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

t "tok turns the home folder into ~uid=N" '[ "$(tok "$HOME/Library/x y")" = "~uid=$(id -u)/Library/x y" ]'
t "untok turns it back" '[ "$(untok "~uid=$(id -u)/Library/x y")" = "$HOME/Library/x y" ]'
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
t "read-only stick refuses with a plain line" 'echo "$out" | grep -q "stick can.t be written to"'
chmod 700 "$STICK/Quarantine/apps"
# tmo stops a hung command
tmo 2 sleep 10; rc=$?
t "tmo stops a hung command" '[ $rc -ne 0 ]'

summary >/dev/null
rm -rf "$T"
echo "RESULT: $PASS passed, $FAIL failed"
[ $FAIL -eq 0 ]
