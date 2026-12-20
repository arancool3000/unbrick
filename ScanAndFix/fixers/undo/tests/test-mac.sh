#!/bin/bash
# Tests for undo-mac.sh against a made-up Mac folder tree (no admin rights needed, changes nothing real).
#   bash tests/test-mac.sh
HERE="$(cd "$(dirname "$0")/.." && pwd)"
T=$(mktemp -d /tmp/undo-mac-test.XXXXXX); trap 'rm -rf "$T"' EXIT
R="$T/root"; S="$T/stick"; mkdir -p "$R/Library/LaunchAgents" "$R/Library/LaunchDaemons" "$R/Library/Logs/DiagnosticReports" \
  "$R/Applications" "$R/Users/test/Library/Logs/DiagnosticReports" "$S"
pass=0; fail=0
ok() { if eval "$2"; then pass=$((pass + 1)); echo "  ok   $1"; else fail=$((fail + 1)); echo "  FAIL $1"; fi; }
ago() { date -r $(( $(date +%s) - $1 )) +%Y%m%d%H%M.%S; }
run() { UNDO_ROOT="$R" UNBRICK_STICK="$S" /bin/bash "$HERE/undo-mac.sh" "$@" 2>&1; }

# 1. a coincidence only: an unrelated app starts crashing after a start-up item appears -> nothing moved
echo '<plist/>' > "$R/Library/LaunchAgents/com.example.helper.plist"; touch -t "$(ago 7200)" "$R/Library/LaunchAgents/com.example.helper.plist"
echo x > "$R/Users/test/Library/Logs/DiagnosticReports/Mail-2026-12-20-100000.ips"; touch -t "$(ago 3600)" "$R/Users/test/Library/Logs/DiagnosticReports/Mail-2026-12-20-100000.ips"
out=$(run auto); echo "$out" | sed 's/^/    | /'
ok "summary names the change and the problem" 'echo "$out" | grep -q "SUMMARY: Today at .* a start-up item was added (com.example.helper), and the app Mail started crashing 60 minutes later"'
ok "weak link: nothing moved" '[ -f "$R/Library/LaunchAgents/com.example.helper.plist" ] && echo "$out" | grep -q "may be a coincidence"'

# 2. kernel panics begin 30 minutes after a new start-up daemon -> moved aside, then one undo puts it back
echo '<plist/>' > "$R/Library/LaunchDaemons/com.example.driverd.plist"; touch -t "$(ago 5400)" "$R/Library/LaunchDaemons/com.example.driverd.plist"
echo p > "$R/Library/Logs/DiagnosticReports/panic-full-2026-12-20-110000.0001.panic"; touch -t "$(ago 3600)" "$R/Library/Logs/DiagnosticReports/panic-full-2026-12-20-110000.0001.panic"
echo p > "$R/Library/Logs/DiagnosticReports/panic-full-2026-12-20-120000.0002.panic"; touch -t "$(ago 600)" "$R/Library/Logs/DiagnosticReports/panic-full-2026-12-20-120000.0002.panic"
out=$(run auto); echo "$out" | sed 's/^/    | /'
ok "panic summary" 'echo "$out" | grep -q "a start-up item was added (com.example.driverd), and .*the Mac started restarting because of a serious error (kernel panic) 30 minutes later.* Still happening"'
ok "daemon moved aside, not deleted" '[ ! -e "$R/Library/LaunchDaemons/com.example.driverd.plist" ] && ls "$R/Library/Application Support/Unbrick/Quarantine/"*/com.example.driverd.plist >/dev/null 2>&1'
ok "FIXED marker line" 'echo "$out" | grep -qE "^  [0-9:]{8} FIXED moved com.example.driverd.plist aside"'
ok "restore log on the stick" 'grep -q "put it back" "$S"/Quarantine/undo-mac-*/RESTORE.txt'
out=$(run auto); echo "$out" | sed 's/^/    | /'
ok "second pass does not move it again, or anything older" '! echo "$out" | grep -q "FIXED moved" && [ -f "$R/Library/LaunchAgents/com.example.helper.plist" ]'
ok "second pass still blames the moved item" 'echo "$out" | grep -q "already moved aside by Unbrick, and"'
out=$(run undo); echo "$out" | sed 's/^/    | /'
ok "undo puts it back" '[ -f "$R/Library/LaunchDaemons/com.example.driverd.plist" ] && echo "$out" | grep -q "FIXED put com.example.driverd.plist back"'
out=$(run history)
ok "history shows undone" 'echo "$out" | grep -q "move aside com.example.driverd.plist \[undone\]"'
out=$(run undo)
ok "nothing left to undo" 'echo "$out" | grep -q "Nothing to undo"'
# 3. move-aside by number, bad input, no raw errors
out=$(run move-aside abc); ok "bad number is explained" 'echo "$out" | grep -q "by its number"'
out=$(run --days zz); ok "bad --days is explained" 'echo "$out" | grep -q "needs a number"'
n=$(run list | grep -F "(com.example.helper)" | sed -E 's/.*\[([0-9]+)\].*/\1/')
out=$(run move-aside "$n"); ok "move-aside N works" '[ ! -e "$R/Library/LaunchAgents/com.example.helper.plist" ]'
out=$(run undo); ok "and is undone" '[ -f "$R/Library/LaunchAgents/com.example.helper.plist" ]'
all=$(run list; run auto; run undo; run history)
ok "no raw shell errors anywhere" '! echo "$all" | grep -qiE "line [0-9]+:|command not found|syntax error|No such file"'
ok "no user or computer names in the logs" '! grep -rqiE "$(id -un)|$(hostname -s)" "$S/Undo" "$S/Quarantine"'
echo "$pass passed, $fail failed"
[ $fail = 0 ]
