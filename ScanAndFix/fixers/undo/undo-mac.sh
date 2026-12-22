#!/bin/bash
# Unbrick: undo the last change on a Mac (bash 3.2, no extra tools).
#   sudo bash undo-mac.sh                 automatic (MODE=auto|ask): list what changed, find when problems began,
#                                         move aside the start-up items that came with the change that started them
#   MODE=scan bash undo-mac.sh            list only, change nothing (same as "list")
#   sudo bash undo-mac.sh move-aside N    move item N from the list aside (app, start-up item or kernel extension)
#   sudo bash undo-mac.sh undo            put back whatever this tool moved last
#   bash undo-mac.sh history | snapshots
#   --days N (default 7)
# Nothing is deleted: items are moved into a Quarantine folder on the same disk, logged on the stick.
# UNDO_ROOT=/some/folder runs everything against a copy of a Mac's folders (used by the tests).

HERE="$(cd "$(dirname "$0")" && pwd)"
STICK="${UNBRICK_STICK:-$(cd "$HERE/../../.." && pwd)}"
R="${UNDO_ROOT:-}"
DAYS=7; CMD=""; ARG=""
while [ $# -gt 0 ]; do
  case "$1" in
    --days) DAYS="$2"; shift 2; continue ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) if [ -z "$CMD" ]; then CMD="$1"; else ARG="$1"; fi ;;
  esac
  shift
done
case "$DAYS" in ''|*[!0-9]*) echo "  --days needs a number of days."; exit 2 ;; esac
[ "$DAYS" -ge 1 ] && [ "$DAYS" -le 365 ] || { echo "  --days needs a number between 1 and 365."; exit 2; }
if [ -z "$CMD" ]; then case "${MODE:-auto}" in scan) CMD=list ;; *) CMD=auto ;; esac; fi
case "$CMD" in auto|list|move-aside|undo|history|snapshots) ;; *) echo "  Unknown command '$CMD'. Try: auto, list, move-aside N, undo, history, snapshots."; exit 2 ;; esac
if [ "$(uname -s)" != Darwin ] && [ -z "$R" ]; then echo "  This part is for Macs. On Linux use undo-linux.sh; on Windows undo.ps1."; exit 2; fi
if [ -z "$R" ] && [ "$(id -u)" != 0 ] && { [ "$CMD" = auto ] || [ "$CMD" = move-aside ] || [ "$CMD" = undo ]; }; then
  if [ -t 0 ]; then exec sudo MODE="${MODE:-auto}" bash "$0" "$CMD" $ARG --days "$DAYS"; fi
  echo "  This needs administrator rights; run it with sudo."; exit 2
fi

NOW=$(date +%s); SINCE=$((NOW - DAYS * 86400)); BASE=$((SINCE - 14 * 86400)); WINDOW=$((2 * 86400))
TMP=$(mktemp -d /tmp/unbrick-undo.XXXXXX 2>/dev/null) || { echo "  Can't make a temporary folder."; exit 2; }
trap 'rm -rf "$TMP"' EXIT     # only our own temporary lists
EV="$TMP/events.tsv"; : > "$EV"

say() { echo "$*"; }
fixed() { echo "  $(date +%H:%M:%S) FIXED $*"; }
warn() { echo "  WARNING: $*"; }
num() { case "$1" in ''|*[!0-9]*) return 1 ;; *) return 0 ;; esac; }
clean() { tr '\t\n' '  ' | cut -c1-120; }

mac_id() {
  local u
  u=$(ioreg -rd1 -c IOPlatformExpertDevice 2>/dev/null | awk -F'"' '/IOPlatformUUID/{print $4; exit}')
  [ -n "$R" ] && u="test-$R"
  [ -z "$u" ] && u=$(hostname)
  printf 'mac-%s' "$(printf '%s' "$u" | shasum -a 256 | cut -c1-12)"
}
ID=$(mac_id)
LOGDIR="$STICK/Undo/last-change/$ID"; LOG="$LOGDIR/log.tsv"
QBASE="$R/Library/Application Support/Unbrick/Quarantine"
MIRROR="$R/Library/Application Support/Unbrick/undo-log.tsv"

# "Yesterday at 18:02" style
when_txt() {
  local t="$1" d0 d1 days
  d0=$(date -j -f "%Y%m%d%H%M%S" "$(date -r "$t" +%Y%m%d)000000" +%s 2>/dev/null)
  d1=$(date -j -f "%Y%m%d%H%M%S" "$(date -r "$NOW" +%Y%m%d)000000" +%s 2>/dev/null)
  days=$(( (d1 - d0 + 43200) / 86400 ))
  if [ "$days" -le 0 ]; then printf 'Today at %s' "$(date -r "$t" +%H:%M)"
  elif [ "$days" -eq 1 ]; then printf 'Yesterday at %s' "$(date -r "$t" +%H:%M)"
  elif [ "$days" -lt 7 ]; then printf 'On %s at %s' "$(date -r "$t" +%A)" "$(date -r "$t" +%H:%M)"
  else printf 'On %s at %s' "$(date -r "$t" '+%e %b' | sed 's/^ //')" "$(date -r "$t" +%H:%M)"; fi
}
lower1() { printf '%s' "$1" | awk '{print tolower(substr($0,1,1)) substr($0,2)}'; }
gap_txt() {
  local s=$1
  if [ "$s" -lt 90 ]; then printf 'within a minute'
  elif [ "$s" -lt 5400 ]; then printf '%d minutes later' $(( (s + 30) / 60 ))
  elif [ "$s" -lt 129600 ]; then printf '%d hours later' $(( (s + 1800) / 3600 ))
  else printf '%d days later' $(( (s + 43200) / 86400 )); fi
}
ago_txt() {
  local s=$1
  if [ "$s" -lt 5400 ]; then printf '%d minutes ago' $(( s / 60 > 0 ? s / 60 : 1 ))
  elif [ "$s" -lt 129600 ]; then printf '%d hours ago' $(( (s + 1800) / 3600 ))
  else printf '%d days ago' $(( (s + 43200) / 86400 )); fi
}

# event line: time <TAB> C|P <TAB> kind/signature <TAB> text <TAB> path
# (empty fields are written as "-": a tab-separated "read" would otherwise run them together)
add() { printf '%s\t%s\t%s\t%s\t%s\n' "$1" "$2" "$3" "$(printf '%s' "$4" | clean)" "${5:--}" >> "$EV"; }
born() { stat -f %B "$1" 2>/dev/null; }

# ------------------------------------------------------------ what changed
collect_changes() {
  local f t name ver proc d sinced
  # 1. every installer and macOS update, from the Mac's own install history
  f="$R/Library/Receipts/InstallHistory.plist"
  sinced=$(date -u -r "$SINCE" +%Y-%m-%dT%H:%M:%SZ)
  if [ -r "$f" ]; then
    plutil -convert xml1 -o - "$f" 2>/dev/null | awk -v since="$sinced" '
      /<dict>/ {d=""; n=""; v=""; p=""; k=""}
      /<key>/ {gsub(/.*<key>|<\/key>.*/, ""); k=$0; next}
      /<date>/ && k=="date" {gsub(/.*<date>|<\/date>.*/, ""); d=$0}
      /<string>/ && k=="displayName" {gsub(/.*<string>|<\/string>.*/, ""); n=$0}
      /<string>/ && k=="displayVersion" {gsub(/.*<string>|<\/string>.*/, ""); v=$0}
      /<string>/ && k=="processName" {gsub(/.*<string>|<\/string>.*/, ""); p=$0}
      /<\/dict>/ && d >= since && n != "" && n !~ /MASReceipt$/ {print d "\t" n "\t" v "\t" p}' |
    while IFS="$(printf '\t')" read -r d name ver proc; do
      t=$(date -j -u -f "%Y-%m-%dT%H:%M:%SZ" "$d" +%s 2>/dev/null) || continue
      case "$proc" in
        softwareupdated|"macOS Installer"*|SoftwareUpdate*) add "$t" C update "macOS installed the update $name" "" ;;
        appstore*|storedownloadd|"App Store") add "$t" C install "the App Store installed $name $ver" "" ;;
        *) add "$t" C install "the installer added $name $ver" "" ;;
      esac
    done
  fi
  # 2. apps copied into Applications (when they were added, not when they were made)
  for f in "$R"/Applications/*.app "$R"/Applications/*/*.app "$R"/Users/*/Applications/*.app; do
    [ -d "$f" ] || continue
    t=""
    if [ -z "$R" ]; then
      d=$(mdls -raw -name kMDItemDateAdded "$f" 2>/dev/null)
      case "$d" in 20*) t=$(date -j -u -f "%Y-%m-%d %H:%M:%S +0000" "$d" +%s 2>/dev/null) ;; esac
    fi
    [ -z "$t" ] && t=$(stat -f %c "$f" 2>/dev/null)
    num "$t" && [ "$t" -ge "$SINCE" ] && add "$t" C app "the app $(basename "$f" .app) was added or updated" "$f"
  done
  # 3. things that start by themselves
  for f in "$R"/Library/LaunchAgents/*.plist "$R"/Library/LaunchDaemons/*.plist "$R"/Users/*/Library/LaunchAgents/*.plist; do
    [ -f "$f" ] || continue
    case "$(basename "$f")" in com.apple.*) continue ;; esac
    t=$(born "$f"); num "$t" || continue
    m=$(stat -f %m "$f" 2>/dev/null); num "$m" && [ "$m" -gt "$t" ] && t=$m
    [ "$t" -ge "$SINCE" ] && add "$t" C launch "a start-up item was added ($(basename "$f" .plist))" "$f"
  done
  # 4. kernel and system extensions
  for f in "$R"/Library/Extensions/*.kext "$R"/Library/SystemExtensions/*/*.systemextension; do
    [ -d "$f" ] || continue
    t=$(born "$f"); num "$t" && [ "$t" -ge "$SINCE" ] && add "$t" C kext "a system extension was added ($(basename "$f"))" "$f"
  done
  # items this tool already moved aside stay in the timeline, so the blame doesn't slide to an older, innocent change
  log_latest | awk -F'\t' '$3=="done" && $8 ~ /^[0-9]+$/ {print $8 "\t" $4 "\t" $6}' |
  while IFS="$(printf '\t')" read -r t k f; do
    [ "$t" -ge "$SINCE" ] && add "$t" C "$k" "a start-up item was added ($(basename "$f" .plist)), already moved aside by Unbrick" "$f"
  done
  # 5. configuration profiles (they can change networks, certificates and security settings)
  if [ -z "$R" ] && [ "$(id -u)" = 0 ] && [ -x /usr/bin/profiles ]; then
    /usr/bin/profiles show -all 2>/dev/null | awk '
      /attribute: name:/ {sub(/.*name: /, ""); n=$0}
      /installationDate:/ {sub(/.*installationDate: /, ""); print $1 " " $2 "\t" n}' |
    while IFS="$(printf '\t')" read -r d name; do
      t=$(date -j -u -f "%Y-%m-%d %H:%M:%S" "$d" +%s 2>/dev/null) || continue
      [ "$t" -ge "$SINCE" ] && add "$t" C profile "a configuration profile was installed ($name)" ""
    done
  fi
}

# ------------------------------------------------------------ when problems began
collect_problems() {
  local f n t app
  for f in "$R"/Library/Logs/DiagnosticReports/* "$R"/Library/Logs/DiagnosticReports/Retired/* "$R"/Users/*/Library/Logs/DiagnosticReports/*; do
    [ -f "$f" ] || continue
    n=$(basename "$f")
    t=$(stat -f %m "$f" 2>/dev/null); num "$t" && [ "$t" -ge "$BASE" ] || continue
    case "$n" in
      *.panic|panic-full-*|Kernel-*|*Kernel_*) add "$t" P kernel "the Mac started restarting because of a serious error (kernel panic)" "" ;;
      JetsamEvent-*) add "$t" P memory "the Mac started running out of memory" "" ;;
      Analytics*|ExcUserFault_*|*.diag|*_resource*|*.spin|*.wakeups*|*.cpu_resource*|*.diskwrites*|*.shutdownStall|*.gpuRestart) ;;
      *.hang) app=$(printf '%s' "$n" | sed -E 's/[-_][0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{6}.*//'); add "$t" P "hang:$app" "the app $app started freezing (not responding)" "" ;;
      *.ips|*.crash) app=$(printf '%s' "$n" | sed -E 's/[-_][0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{6}.*//; s/\.(ips|crash)$//')
                     add "$t" P "crash:$app" "the app $app started crashing" "" ;;
    esac
  done
  # A Mac that froze or lost power leaves no reliable trace that can be read quickly, so only the reports above are used.
}

# ------------------------------------------------------------ the shared plain-English summary
# Same rule as Linux and Windows: blame a problem on the newest change in the 2 days before it FIRST happened
# (the newest one naming the crashing app, if any);
# a problem already seen before the period (or before any change) is not blamed on anything.
correlate() {
  sort -n "$EV" | awk -F'\t' -v since="$SINCE" -v win="$WINDOW" -v now="$NOW" '
    $2=="C" { nc++; ct[nc]=$1; cx[nc]=$4; ck[nc]=$3; cp[nc]=$5; next }
    $2=="P" { s=$3; if (!(s in first)) { first[s]=$1; txt[s]=$4; order[++np]=s } last[s]=$1; cnt[s]++ }
    END {
      for (i=1; i<=np; i++) { s=order[i]; f=first[s]; if (f < since) continue
        b=0; t=0; n=s; sub(/^(crash|hang):/, "", n); n=tolower(n)
        for (j=1; j<=nc; j++) if (ct[j] <= f && f - ct[j] <= win) { b=j; if (n != s && length(n) >= 3 && index(tolower(cx[j]), n)) t=j }
        if (t) b=t
        if (b) print b "\t" ct[b] "\t" ck[b] "\t" cx[b] "\t" cp[b] "\t" f "\t" last[s] "\t" cnt[s] "\t" txt[s] "\t" s }
    }' | sort -t "$(printf '\t')" -k1,1n -k6,6n > "$TMP/blamed.tsv"
}

summary() {
  local b ct ck cx cp f l c tx prev="" line="" still=0 lastseen=0 n=0
  while IFS="$(printf '\t')" read -r b ct ck cx cp f l c tx sig; do
    if [ "$b" != "$prev" ]; then
      [ -n "$line" ] && finish_line "$line" "$still" "$lastseen"
      line="$(when_txt "$ct") $cx, and"; prev=$b; still=0; lastseen=0; n=0
    fi
    n=$((n + 1))
    [ $n -le 3 ] && { [ $n -gt 1 ] && line="$line;"; line="$line $tx $(gap_txt $((f - ct)))"; }
    [ "$l" -gt "$lastseen" ] && lastseen=$l
    [ $((NOW - l)) -lt 86400 ] && still=1
  done < "$TMP/blamed.tsv"
  [ -n "$line" ] && finish_line "$line" "$still" "$lastseen"
  if [ ! -s "$TMP/blamed.tsv" ]; then
    local fp lc
    fp=$(awk -F'\t' -v s="$SINCE" '$2=="P" && $1>=s' "$EV" | sort -n | head -1)
    lc=$(awk -F'\t' '$2=="C"' "$EV" | sort -n | tail -1)
    if [ -n "$fp" ]; then
      say "  SUMMARY: Problems were found ($(printf '%s' "$fp" | cut -f4), first $(lower1 "$(when_txt "$(printf '%s' "$fp" | cut -f1)")"), but nothing changed in the 2 days before they began, so undoing a change is unlikely to help."
    elif [ -n "$lc" ]; then
      say "  SUMMARY: No crashes or failures found. The last change: $(when_txt "$(printf '%s' "$lc" | cut -f1)") $(printf '%s' "$lc" | cut -f4)."
    else
      say "  SUMMARY: Nothing changed and nothing failed in this period."
    fi
  fi
}
finish_line() {
  if [ "$2" = 1 ]; then say "  SUMMARY: $1. Still happening (last $(ago_txt $((NOW - $3))))."
  else say "  SUMMARY: $1. It has not happened again since $(lower1 "$(when_txt "$3")")."; fi
}

list_all() {
  local i=0 t k x p
  say "[Undo the last change] What changed on this Mac in the last $DAYS days"
  awk -F'\t' -v s="$SINCE" '$2=="C" && $1>=s' "$EV" | sort -rn > "$TMP/changes.tsv"
  [ -s "$TMP/changes.tsv" ] || say "  nothing was installed or added"
  while IFS="$(printf '\t')" read -r t _ k x p; do
    i=$((i + 1))
    [ $i -le 20 ] || continue
    if [ "$p" != "-" ]; then say "  $(when_txt "$t") [$i]: $x"; else say "  $(when_txt "$t"): $x"; fi
  done < "$TMP/changes.tsv"
  [ $i -le 20 ] || say "  and $((i - 20)) more"
  local probs
  probs=$(awk -F'\t' -v s="$SINCE" '$2=="P" && $1>=s {if (!($3 in f)) {f[$3]=$1; t[$3]=$4; o[++n]=$3} c[$3]++}
    END {for (i=1;i<=n && i<=6;i++) {x=t[o[i]]; sub(/ started /, " kept ", x); printf "%s%s (%d times)", (i>1?"; ":""), x, c[o[i]]}}' "$EV")
  say "  Problems in the same period: ${probs:-none found}"
}

# ------------------------------------------------------------ the undo log
log_add() {   # id time state kind what from to change-time (written to both copies; fails when the stick's copy can't be written)
  local rc=0
  { mkdir -p "$LOGDIR" && printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$1" "$2" "$3" "$4" "$5" "$6" "$7" "${8:--}" >> "$LOG"; } 2>/dev/null || rc=1
  mkdir -p "$(dirname "$MIRROR")" 2>/dev/null && printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$1" "$2" "$3" "$4" "$5" "$6" "$7" "${8:--}" >> "$MIRROR" 2>/dev/null
  return $rc
}
log_latest() {  # newest state of every entry, oldest first
  # one copy may have missed lines (stick full or away): for each entry the copy with more lines is complete
  { cat "$LOG" 2>/dev/null; echo "=mirror="; cat "$MIRROR" 2>/dev/null; } | awk -F'\t' '
    $0=="=mirror=" { m=1; next }  NF < 7 { next }
    { if (!($1 in seen)) { seen[$1]=1; o[++n]=$1 } c[m+0,$1]++; s[m+0,$1]=$0 }
    END { for (i=1;i<=n;i++) { w = (c[1,o[i]]+0 > c[0,o[i]]+0) ? 1 : 0; print s[w,o[i]] } }' | sort -t "$(printf '\t')" -k1,1
}

already_moved() { log_latest | awk -F'\t' -v p="$1" '$3=="done" && $6==p {f=1} END {exit !f}'; }

move_aside() {   # path kind [change time] -> moved into Quarantine on the same disk, logged first
  local src="$1" kind="$2" ctime="${3:-}" id dst
  id="$(date +%Y%m%d-%H%M%S)-$$-$RANDOM"
  dst="$QBASE/$id/$(basename "$src")"
  if already_moved "$src"; then say "  $(basename "$src") was already moved aside earlier (undo: undo-mac.sh undo)"; return 0; fi
  mkdir -p "$QBASE/$id" 2>/dev/null || { warn "couldn't make the Quarantine folder, so nothing was moved."; return 1; }
  log_add "$id" "$(date +%s)" started "$kind" "move aside $(basename "$src")" "$src" "$dst" "$ctime" || { warn "can't write the undo log on the stick, so nothing was moved."; return 1; }
  if [ "$kind" = launch ] && [ -z "$R" ]; then
    case "$src" in
      */LaunchDaemons/*) launchctl bootout system "$src" </dev/null >/dev/null 2>&1 ;;
      /Users/*) u=$(stat -f %u "$src" 2>/dev/null); num "$u" && launchctl bootout "gui/$u" "$src" </dev/null >/dev/null 2>&1 ;;
      *) for u in $(ps -axo uid=,comm= | awk '/loginwindow/{print $1}' | sort -u); do launchctl bootout "gui/$u" "$src" </dev/null >/dev/null 2>&1; done ;;
    esac
  fi
  if mv "$src" "$dst" 2>/dev/null; then
    printf '%s\n  was: %s\n  put it back: sudo mv "%s" "%s"\n' "$(basename "$src")" "$src" "$dst" "$src" >> "$QBASE/$id/RESTORE.txt"
    mkdir -p "$STICK/Quarantine/undo-$ID" 2>/dev/null && cat "$QBASE/$id/RESTORE.txt" >> "$STICK/Quarantine/undo-$ID/RESTORE.txt" 2>/dev/null
    log_add "$id" "$(date +%s)" done "$kind" "move aside $(basename "$src")" "$src" "$dst" "$ctime"
    fixed "moved $(basename "$src") aside (it is kept, not deleted; undo: undo-mac.sh undo)"
    return 0
  fi
  log_add "$id" "$(date +%s)" failed "$kind" "move aside $(basename "$src")" "$src" "$dst" "$ctime"
  warn "couldn't move $(basename "$src") (it may be protected by macOS); nothing was changed."
  return 1
}

cmd_undo() {   # everything the last run moved (the run's number is the third part of the id), newest first
  local rows row last rc=0
  # "started" with the item in Quarantine: the run was cut off between the move and its log line
  rows=$(log_latest | while IFS= read -r row; do
    st=$(printf '%s' "$row" | cut -f3)
    if [ "$st" = done ] || { [ "$st" = started ] && [ -e "$(printf '%s' "$row" | cut -f7)" ]; }; then printf '%s\n' "$row"; fi
  done)
  [ -n "$rows" ] || { say "  Nothing to undo: Unbrick hasn't moved anything on this Mac."; return 0; }
  last=$(printf '%s\n' "$rows" | tail -1 | cut -f1 | cut -d- -f3)
  printf '%s\n' "$rows" | awk -F'\t' -v p="$last" '{split($1, a, "-"); if (a[3]==p) r[++n]=$0; else n=0} END {for (i=n;i>0;i--) print r[i]}' > "$TMP/undo.tsv"
  while IFS= read -r row <&3; do undo_one "$row" || rc=1; done 3< "$TMP/undo.tsv"
  return $rc
}

undo_one() {
  local id t st kind what from to ctime
  IFS="$(printf '\t')" read -r id t st kind what from to ctime <<EOF
$1
EOF
  say "  Undoing: $what ($(lower1 "$(when_txt "$t")"))"
  if [ -e "$from" ]; then warn "something new is already at $from, so the old one was left in $to."; return 1; fi
  mkdir -p "$(dirname "$from")" 2>/dev/null
  if mv "$to" "$from" 2>/dev/null; then
    if [ "$kind" = launch ] && [ -z "$R" ]; then
      case "$from" in */LaunchDaemons/*) launchctl bootstrap system "$from" </dev/null >/dev/null 2>&1 ;; esac
    fi
    log_add "$id" "$(date +%s)" undone "$kind" "$what" "$from" "$to" "$ctime"
    fixed "put $(basename "$from") back where it was$([ "$kind" = launch ] && echo " (start-up items start again at the next login or restart)")"
    return 0
  fi
  warn "couldn't put $(basename "$from") back; it is in $to."
  return 1
}

cmd_history() {
  local rows
  rows=$(log_latest)
  [ -n "$rows" ] || { say "  Unbrick hasn't changed anything on this Mac."; return 0; }
  printf '%s\n' "$rows" | while IFS="$(printf '\t')" read -r id t st kind what from to ctime; do
    say "  $(when_txt "$t"): $what [$st]"
  done
}

cmd_snapshots() {
  local before snaps s d t best="" first_prob
  first_prob=$(awk -F'\t' 'NR==1{print $6}' "$TMP/blamed.tsv" 2>/dev/null)
  before=$(awk -F'\t' 'NR==1{print $2}' "$TMP/blamed.tsv" 2>/dev/null)
  [ -z "$R" ] || return 0
  snaps=$(tmutil listlocalsnapshots / 2>/dev/null | grep -o 'com.apple.TimeMachine.[0-9-]*' )
  if [ -z "$snaps" ]; then
    say "  Time Machine: no snapshots on this Mac's disk. A Time Machine backup drive, if you have one, can still restore it."
    return 0
  fi
  for s in $snaps; do
    d=${s#com.apple.TimeMachine.}
    t=$(date -j -f "%Y-%m-%d-%H%M%S" "$d" +%s 2>/dev/null) || continue
    if [ -n "$before" ]; then [ "$t" -lt "$before" ] && best=$t; else best=$t; fi
  done
  if [ -n "$best" ]; then
    say "  Time Machine: this Mac has a snapshot from $(lower1 "$(when_txt "$best")")$([ -n "$before" ] && echo ", before the change")."
    say "  To return the whole Mac to it: restart into Recovery (Apple silicon: hold the power button; Intel: hold Cmd+R),"
    say "  choose 'Restore from Time Machine', pick this disk and the snapshot from that time. Files made since are lost, so copy them first."
  else
    say "  Time Machine: the snapshots on this Mac are all newer than the change, so they can't take it back."
  fi
  : "$first_prob"
}

# ------------------------------------------------------------ main
if [ "$CMD" = undo ]; then cmd_undo; exit $?; fi
if [ "$CMD" = history ]; then cmd_history; exit 0; fi

collect_changes
collect_problems
correlate

if [ "$CMD" = snapshots ]; then cmd_snapshots; exit 0; fi
list_all
summary

if [ "$CMD" = move-aside ]; then
  num "$ARG" || { say "  Say which item to move aside, by its number in the list, e.g.: undo-mac.sh move-aside 2"; exit 2; }
  row=$(sed -n "${ARG}p" "$TMP/changes.tsv")
  p=$(printf '%s' "$row" | cut -f5); k=$(printf '%s' "$row" | cut -f3)
  [ -n "$p" ] && [ "$p" != "-" ] || { say "  Item $ARG can't be moved aside (only apps, start-up items and extensions can)."; exit 2; }
  case "$p" in "$R"/System/*|"$R"/Applications/Safari.app) say "  That item belongs to macOS and is left alone."; exit 2 ;; esac
  move_aside "$p" "$k" "$(printf '%s' "$row" | cut -f1)"; rc=$?
  [ "$k" = kext ] && [ $rc = 0 ] && say "  Restart the Mac so it stops loading the extension."
  exit $rc
fi

if [ "$CMD" = auto ]; then
  bad=0; acted=0
  # Act only on a strong link, still happening in the last day: a system-wide problem (kernel panic; not low
  # memory, which any big app causes) that began after the change, or the crashing app is the thing that changed. Other links are only reported.
  awk -F'\t' -v now="$NOW" 'now - $7 < 86400 {
      sig=$10; name=sig; sub(/^(crash|hang):/, "", name)
      strong = (sig=="kernel")
      if (!strong && name != sig && length(name) >= 3) { a=tolower($4); n=tolower(name); strong = index(a, n) > 0 }
      if (strong) print $1; else weak[$1]=1 }
    END { for (w in weak) print "weak\t" w }' "$TMP/blamed.tsv" > "$TMP/links.txt"
  grep -v '^weak' "$TMP/links.txt" | sort -u > "$TMP/live.txt"
  if grep -q '^weak' "$TMP/links.txt" && [ ! -s "$TMP/live.txt" ]; then
    say "  The timing above may be a coincidence (an app crashing that has nothing to do with what changed), so nothing was moved."
    say "  To move an item aside anyway, use its number from the list: sudo bash undo-mac.sh move-aside N"
  fi
  while read -r b; do
    [ -n "$b" ] || continue
    ct=$(awk -F'\t' -v b="$b" '$1==b {print $2; exit}' "$TMP/blamed.tsv")
    # every start-up item and extension added within 30 minutes of that change came with it
    awk -F'\t' -v t="$ct" '$2=="C" && ($3=="launch") && $1 >= t - 600 && $1 <= t + 600 {print $1 "\t" $5}' "$EV" | sort -u > "$TMP/items.txt"
    if [ -s "$TMP/items.txt" ]; then
      while IFS="$(printf '\t')" read -r it p; do
        if already_moved "$p"; then say "  $(basename "$p") was already moved aside earlier (undo: undo-mac.sh undo)"; continue; fi
        [ -e "$p" ] || continue
        if [ "${MODE:-auto}" = ask ] && { : </dev/tty; } 2>/dev/null; then
          printf '  Move %s aside? [y/N] ' "$(basename "$p")" >/dev/tty; a=""; read -r a </dev/tty
          case "$a" in [yY]*) ;; *) say "  Move $(basename "$p") aside? -> no"; continue ;; esac
        fi
        if move_aside "$p" launch "$it"; then acted=1; else bad=1; fi
      done < "$TMP/items.txt"
    fi
    awk -F'\t' -v t="$ct" '$2=="C" && ($3=="kext" || $3=="app") && $1 >= t - 600 && $1 <= t + 600 {print $3 "\t" $4}' "$EV" | sort -u |
    while IFS="$(printf '\t')" read -r k x; do
      n=$(awk -F'\t' -v x="$x" '$4==x {print NR; exit}' "$TMP/changes.tsv")
      say "  It came with: $x. To move it aside too: sudo bash undo-mac.sh move-aside $n"
    done
    ck=$(awk -F'\t' -v b="$b" '$1==b {print $3; exit}' "$TMP/blamed.tsv")
    case "$ck" in update) say "  macOS updates can't be taken back one by one; see the Time Machine line below, or wait for Apple's fix."; bad=1 ;; esac
  done < "$TMP/live.txt"
  cmd_snapshots
  [ $acted = 1 ] && say "  If anything looks worse, one command puts it all back: sudo bash undo-mac.sh undo"
  exit $bad
fi
exit 0
