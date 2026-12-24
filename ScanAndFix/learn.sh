#!/bin/bash
# The stick's memory. Every repair is saved as a "case": the problems the scan found,
# the commands that were run, and whether the computer was actually fixed.
# Before the next repair, matching past cases are handed to the AI, best results first,
# so fixes that worked before are tried first and fixes that failed are avoided.
#
#   learn.sh recall <report>                     print past cases that match this report
#   learn.sh record <report> <ai-log> <fixed:yes|no|partly>
#
# Cases are anonymised: user names, home folders, computer names, IP and MAC addresses,
# long ID strings, passwords and recovery keys are stripped before saving. Stored in <stick>/Learned/cases.jsonl.
STICK="$(cd "$(dirname "$0")/.." && pwd)"; DB="$STICK/Learned/cases.jsonl"; mkdir -p "$STICK/Learned"

# With python3 the same job is done by learnhw.py, which also tags each case with the kind of computer
# (model, CPU/graphics maker, disk type, system build; never serial numbers) and its exact error signature,
# and recalls same-hardware + same-error cases first. The jq code below stays as the fallback.
case "$1" in recall|record)
  # (on a Mac without Apple's developer tools, python3 is only a placeholder that pops up an install box)
  if command -v python3 >/dev/null 2>&1 && { [ "$(uname -s)" != Darwin ] || [ "$(command -v python3)" != /usr/bin/python3 ] || xcode-select -p >/dev/null 2>&1; } && [ -f "$STICK/ScanAndFix/learnhw.py" ]; then
    UNBRICK_STICK="$STICK" python3 "$STICK/ScanAndFix/learnhw.py" "$@" 2>/dev/null && exit 0
  fi;;
esac

# the lines of a report that describe a problem (not the "OK" lines)
problems() { grep -i -E "error|fail|warn|found|corrupt|throttl|crash|stopped|not match|could not|problem|bsod|under-voltage|unable" "$1" \
  | grep -v -i -E "no problems|nothing found|found no" | sort -u | head -40; }
anon() { sed -E -e "s#/(Users|home)/[^/ ]+#/\1/USER#g" -e "s#C:\\\\Users\\\\[^\\\\ ]+#C:\\\\Users\\\\USER#g" \
  -e "s/$(hostname -s 2>/dev/null || echo NOHOST)/HOST/g" -e "s/$(id -un 2>/dev/null || echo NOUSER)/USER/g" \
  -e 's/[0-9]{6}([ -]?[0-9]{6}){7}/SECRET/g' -e 's/([A-Z0-9]{4}-){5}[A-Z0-9]{4}/SECRET/g' \
  -e 's/([Pp]ass(word|phrase|wd)?|PSK|psk)([ =:]+)[^ ,]+/\1\3SECRET/g' \
  -e 's/([0-9]{1,3}\.){3}[0-9]{1,3}/IP/g' -e 's/([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}/MAC/g' -e 's/[0-9a-fA-F]{24,}/ID/g'; }
# short fingerprint words for matching: drop numbers, paths and dates
keys() { problems "$1" | anon | tr 'A-Z' 'a-z' | tr -c 'a-z0-9_.-' '\n' | grep -E '^[a-z][a-z0-9_.-]{3,}$' \
  | grep -v -E '^(user|host|found|error|with|from|this|that|have|been)$' | sort -u; }

case "$1" in
recall)
  [ -s "$DB" ] || exit 0
  command -v jq >/dev/null || exit 0
  K=$(keys "$2" | tr '\n' ' ')
  [ -z "$K" ] && exit 0
  # score each past case by shared problem words; successes count double, failures are kept as warnings
  jq -c --arg k "$K" '
    ($k | split(" ") | map(select(length>0))) as $want
    | . as $c | ([$want[] | select(. as $w | $c.keys | index($w))] | length) as $hit
    | select($hit >= 2)
    | {score: ($hit * (if .fixed=="yes" then 2 elif .fixed=="partly" then 1 else 0.5 end)), case: .}' "$DB" \
  | jq -s 'sort_by(-.score) | .[:6] | .[] | .case' \
  | jq -r '"- On a \(.os) computer with: \(.problems | join("; ") | .[0:400])\n  ran: \(.commands | join(" && ") | .[0:500])\n  result: \(if .fixed=="yes" then "FIXED IT" elif .fixed=="partly" then "partly fixed" else "did NOT fix it, avoid repeating" end)"'
  ;;
record)
  command -v jq >/dev/null || { echo "(jq missing: case not saved)"; exit 0; }
  P=$(problems "$2" | anon | jq -R . | jq -s .)
  C=$(grep -E '^\$ ' "$3" 2>/dev/null | sed 's/^\$ //' | anon | jq -R . | jq -s .)
  K=$(keys "$2" | jq -R . | jq -s .)
  jq -c -n --arg os "$(uname -s) $(uname -m)" --arg d "$(date +%F)" --arg f "$4" \
    --argjson p "$P" --argjson c "$C" --argjson k "$K" \
    '{date:$d, os:$os, problems:$p, commands:$c, fixed:$f, keys:$k}' >> "$DB"
  echo "Saved to the stick's memory. Repairs learned so far: $(wc -l < "$DB" | tr -d ' ')."
  ;;
*) echo "usage: learn.sh recall <report> | record <report> <ai-log> <yes|no|partly>"; exit 1;;
esac
