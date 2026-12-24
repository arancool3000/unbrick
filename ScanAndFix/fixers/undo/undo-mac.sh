#!/bin/bash
# Unbrick: undo the last change on a Mac (bash 3.2, no extra tools).
#   bash undo-mac.sh                      list what changed and when problems began, change nothing (same as "list")
#   sudo bash undo-mac.sh auto            move aside the start-up items that came with the change that started the
#                                         trouble (sudo MODE=ask bash ... asks first)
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
# sudo drops a MODE written in front of it, so without a word and without MODE=auto or ask this only looks
if [ -z "$CMD" ]; then case "${MODE:-}" in auto|ask) CMD=auto ;; *) CMD=list ;; esac; fi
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

# in the app there are buttons; otherwise somebody is typing commands
press() { if [ -n "$UNBRICK_STICK" ]; then printf 'press %s' "$1"; else printf "type \"sudo bash '%s'%s\"" "$HERE/undo-mac.sh" "${2:+ $2}"; fi; }

# "Yesterday at 18:02" style
TODAY=$(date -r "$NOW" +%Y%m%d); TODAY0=$(date -j -f "%Y%m%d%H%M%S" "${TODAY}000000" +%s 2>/dev/null)
when_txt() {
  local t="$1" d0 d1="$TODAY0" days
  [ "$(date -r "$t" +%Y%m%d)" = "$TODAY" ] && { printf 'Today at %s' "$(date -r "$t" +%H:%M)"; return; }
  d0=$(date -j -f "%Y%m%d%H%M%S" "$(date -r "$t" +%Y%m%d)000000" +%s 2>/dev/null)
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
  if [ "$s" -lt 120 ]; then printf '1 minute ago'
  elif [ "$s" -lt 5400 ]; then printf '%d minutes ago' $(( s / 60 ))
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
      /<dict>/ {d=""; n=""; v=""; p=""; k=""; quiet=0}
      /<key>/ {gsub(/.*<key>|<\/key>.*/, ""); k=$0; next}
      /<string>/ && k=="contentType" {quiet=($0 ~ /config-data/)}
      /<date>/ && k=="date" {gsub(/.*<date>|<\/date>.*/, ""); d=$0}
      /<string>/ && k=="displayName" {gsub(/.*<string>|<\/string>.*/, ""); n=$0}
      /<string>/ && k=="displayVersion" {gsub(/.*<string>|<\/string>.*/, ""); v=$0}
      /<string>/ && k=="processName" {gsub(/.*<string>|<\/string>.*/, ""); p=$0}
      # not the lists of known viruses and the like, which macOS renews by itself every few days: they are never "the change"
      /<\/dict>/ && d >= since && n != "" && !quiet && n !~ /MASReceipt$|^XProtect|^MRTConfig|^Gatekeeper|ConfigData$|Configuration Data$/ {
        gsub(/&amp;/, "\\&", n); if (v !~ /[^ ]/) v="-"; if (p !~ /[^ ]/) p="-"; print d "\t" n "\t" v "\t" p}' |
    while IFS="$(printf '\t')" read -r d name ver proc; do
      t=$(date -j -u -f "%Y-%m-%dT%H:%M:%SZ" "$d" +%s 2>/dev/null) || continue
      [ "$ver" = "-" ] && ver=""; [ -n "$ver" ] && ver=" $ver"
      case "$proc" in
        softwareupdated|"macOS Installer"*|SoftwareUpdate*) add "$t" C update "macOS installed the update $name" "" ;;
        appstore*|storedownloadd|"App Store") add "$t" C install "the App Store installed $name$ver" "" ;;
        *) add "$t" C install "the installer added $name$ver" "" ;;
      esac
    done
  fi
  # 2. apps copied into Applications (when they were added, not when they were made)
  local apps i sinceu
  apps=()
  for f in "$R"/Applications/*.app "$R"/Applications/*/*.app "$R"/Users/*/Applications/*.app; do [ -d "$f" ] && apps+=("$f"); done
  if [ ${#apps[@]} -gt 0 ]; then
    # one question for all the apps (one each takes many seconds); one by one only if an answer is missing
    mdls -name kMDItemDateAdded "${apps[@]}" 2>/dev/null | sed -n 's/^kMDItemDateAdded *= *//p' > "$TMP/added.txt"
    if [ "$(grep -c '' "$TMP/added.txt")" -ne ${#apps[@]} ]; then
      for f in "${apps[@]}"; do d=$(mdls -raw -name kMDItemDateAdded "$f" 2>/dev/null); printf '%s\n' "${d:-?}"; done > "$TMP/added.txt"
    fi
    sinceu=$(date -u -r "$SINCE" "+%Y-%m-%d %H:%M:%S"); i=0
    while IFS= read -r d <&4; do
      f="${apps[$i]}"; i=$((i + 1)); t=""
      case "$d" in 20*) [[ "$d" < "$sinceu" ]] && continue; t=$(date -j -u -f "%Y-%m-%d %H:%M:%S +0000" "$d" +%s 2>/dev/null) ;; esac
      [ -z "$t" ] && t=$(stat -f %c "$f" 2>/dev/null)
      num "$t" && [ "$t" -ge "$SINCE" ] && add "$t" C app "the app $(basename "$f" .app) was added or updated" "$f"
    done 4< "$TMP/added.txt"
  fi
  # 3. things that start by themselves (made or changed since; Unbrick's own are not "the change")
  printf '%s\0' "$R"/Library/LaunchAgents/*.plist "$R"/Library/LaunchDaemons/*.plist "$R"/Users/*/Library/LaunchAgents/*.plist |
    xargs -0 stat -f '%B%t%m%t%N' 2>/dev/null | awk -F'\t' -v s="$SINCE" '
      { t=$1+0; if ($2+0 > t) t=$2+0; n=$3; sub(/.*\//, "", n); if (t < s || n ~ /^com\.(apple|unbrick)\./) next
        x=n; sub(/\.plist$/, "", x); printf "%d\tC\tlaunch\ta start-up item was added (%s)\t%s\n", t, substr(x, 1, 90), $3 }' >> "$EV"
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
  # one "stat" and one "awk" for all the reports: a Mac can have thousands
  printf '%s\0' "$R"/Library/Logs/DiagnosticReports/* "$R"/Library/Logs/DiagnosticReports/Retired/* "$R"/Users/*/Library/Logs/DiagnosticReports/* |
    xargs -0 stat -f '%m%t%N' 2>/dev/null | awk -F'\t' -v base="$BASE" '
      function ev(sig, text) { printf "%d\tP\t%s\t%s\t-\n", $1, sig, substr(text, 1, 120) }
      $1+0 < base { next }
      { n=$2; sub(/.*\//, "", n); app=n; sub(/[-_][0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]-[0-9][0-9][0-9][0-9][0-9][0-9].*/, "", app); sub(/\.(ips|crash)$/, "", app) }
      n ~ /\.panic$|^panic-full-|^Kernel-|Kernel_/ { ev("kernel", "the Mac started restarting because of a serious error (kernel panic)"); next }
      n ~ /^JetsamEvent-/ { ev("memory", "the Mac started running out of memory"); next }
      n ~ /^Analytics|^ExcUserFault_|\.diag$|_resource|\.spin$|\.wakeups|\.diskwrites|\.shutdownStall$|\.gpuRestart$/ { next }
      n ~ /\.hang$/ { ev("hang:" app, "the app " app " started freezing (not responding)"); next }
      n ~ /\.(ips|crash)$/ { ev("crash:" app, "the app " app " started crashing") }' >> "$EV"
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
  : > "$TMP/summary.txt"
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
  sort -t "$(printf '\t')" -k1,1rn -k2,2rn "$TMP/summary.txt" | head -3 | cut -f3-
  n=$(grep -c '' "$TMP/summary.txt"); [ "$n" -gt 3 ] && say "  ($((n - 3)) older changes were also followed by problems)"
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
finish_line() {   # -> summary.txt: still happening (1/0), last seen, the sentence
  if [ "$2" = 1 ]; then set -- "$1. Still happening (last $(ago_txt $((NOW - $3))))." 1 "$3"
  else set -- "$1. It has not happened again since $(lower1 "$(when_txt "$3")")." 0 "$3"; fi
  printf '%s\t%s\t  SUMMARY: %s\n' "$2" "$3" "$1" >> "$TMP/summary.txt"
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
    END {for (i=1;i<=n && i<=6;i++) {x=t[o[i]]; m=c[o[i]]; if (m > 1) sub(/ started /, " kept ", x); printf "%s%s (%s)", (i>1?"; ":""), x, (m > 1 ? m " times" : "once")}; if (n > 6) printf "; and %d more", n - 6}' "$EV")
  say "  Problems in the same period: ${probs:-none found}"
  probs=$(awk -F'\t' -v s="$SINCE" '$2=="1" && $1>=s' "$TMP/others.tsv" | head -5 | while IFS= read -r t; do printf '%s; ' "$(named "$t")"; done)
  [ -z "$probs" ] || say "  Changed by Unbrick's other tools: ${probs%; }"
}

# ------------------------------------------------------------ what other Unbrick tools changed here
outstanding() {   # is there anything in this record that hasn't been put back yet?
  local d; d=$(dirname "$1")
  case "$(basename "$d")" in undone-*) return 1 ;; esac
  [ -e "$d/undone" ] || [ -e "$d/UNDONE" ] && return 1
  [ -d "$1" ] && return 0
  [ -n "$(head -c 1000000 "$1" 2>/dev/null | grep -v '^NOTE' | tr '\n' ' ' | sed -E 's/"[^"]*"[[:space:]]*:[[:space:]]*\[[[:space:]]*\]//g' | tr -d '][{}, \t\r')" ]
}
others() {   # time, 1 = surely this Mac (c = only made copies), name, how to undo it; newest first (records.tsv says where each tool keeps its list)
  local tab name sys how where spot sure b rest f t pc
  tab=$(printf '\t'); pc=${ID#mac-}; pc=${pc:0:8}
  tr -d '\r' < "$HERE/records.tsv" 2>/dev/null | while IFS="$tab" read -r name sys how where; do
    case "$name" in '#'*|'') continue ;; esac
    case "$sys" in *M*) ;; *) continue ;; esac
    [ "$how" = "-" ] && how="open More tools, \"$name\", and press Undo"
    for spot in "$(printf '%s' "$where" | sed "s/{pc}/$pc/")" "$(printf '%s' "$where" | sed 's/-{pc}//')"; do   # older versions had no code
      sure=0; rest=${spot#*\}/}
      case "$spot" in *"-$pc-"*) sure=1 ;; esac
      case "$spot" in
        '{stick}'/*) set -- "$STICK" ;;
        '{reports}'/*) set -- "$STICK/Reports" "${TMPDIR:-/tmp}/unbrick-reports" ;;
        '{home}'/*) sure=1; if [ -n "$R" ]; then set -- "$R"/Users/*; else set -- "${UNBRICK_HOME:-$HOME}" "$HOME" "/Users/${SUDO_USER:-Shared}"; fi ;;
        /*) sure=1; rest=${spot#/}; set -- "$R/" ;;
        *) continue ;;
      esac
      case "$sys" in *c*) sure=c ;; esac
      for b in "$@"; do
        ( cd "$b" 2>/dev/null || exit 0; IFS=
          for f in $rest; do
            [ -e "$f" ] && outstanding "$f" || continue
            t=$(stat -f %m "$f" 2>/dev/null); num "$t" && printf '%s\t%s\t%s\t%s\n' "$t" "$sure" "$name" "$how"
          done )
      done
    done
  done | sort -rn | awk -F'\t' '!seen[$3]++'
}
named() {   # "Louder speakers (today at 14:02)" from one line of others
  printf '%s (%s%s)' "$(printf '%s' "$1" | cut -f3)" "$(lower1 "$(when_txt "$(printf '%s' "$1" | cut -f1)")")" \
    "$(case "$(printf '%s' "$1" | cut -f2)" in 1) ;; c) echo ", only made copies" ;; *) echo ", from this stick, maybe on another computer" ;; esac)"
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

already_moved() { [ ! -e "$1" ] && log_latest | awk -F'\t' -v p="$1" '$3=="done" && $6==p {f=1} END {exit !f}'; }

move_aside() {   # path kind [change time] -> moved into Quarantine on the same disk, logged first
  local src="$1" kind="$2" ctime="${3:-}" id dst
  id="$(date +%Y%m%d-%H%M%S)-$$-$RANDOM"
  dst="$QBASE/$id/$(basename "$src")"
  if already_moved "$src"; then say "  $(basename "$src") was already moved aside earlier (Undo puts it back)"; return 0; fi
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
    fixed "moved $(basename "$src") aside (it is kept, not deleted; Undo puts it back)"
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
  others > "$TMP/others.tsv"
  if [ -z "$rows" ]; then
    if [ ! -s "$TMP/others.tsv" ]; then say "  Nothing to undo: Unbrick has no change on record here that can be put back."; return 0; fi
    say "  This tool has nothing to undo itself. Changes made by other Unbrick tools:"
    head -10 "$TMP/others.tsv" | while IFS= read -r row; do say "    $(named "$row")"; done
    row=$( { grep "$(printf '^[0-9]*\t1\t')" "$TMP/others.tsv"; grep "$(printf '^[0-9]*\t0\t')" "$TMP/others.tsv"; cat "$TMP/others.tsv"; } | head -1)
    if [ "$(printf '%s' "$row" | cut -f2)" = c ]; then say "  Next: nothing needs undoing. To take those copies away, $(printf '%s' "$row" | cut -f4)."
    elif [ "$(printf '%s' "$row" | cut -f2)" = 1 ]; then say "  Next: to undo $(printf '%s' "$row" | cut -f3), $(printf '%s' "$row" | cut -f4)."
    else say "  Next: if $(printf '%s' "$row" | cut -f3) was used on this Mac, $(printf '%s' "$row" | cut -f4)."; fi
    return 0
  fi
  last=$(printf '%s\n' "$rows" | tail -1 | cut -f1 | cut -d- -f3)
  printf '%s\n' "$rows" | awk -F'\t' -v p="$last" '{split($1, a, "-"); if (a[3]==p) r[++n]=$0; else n=0} END {for (i=n;i>0;i--) print r[i]}' > "$TMP/undo.tsv"
  while IFS= read -r row <&3; do undo_one "$row" || rc=1; done 3< "$TMP/undo.tsv"
  last=$(( $(printf '%s\n' "$rows" | grep -c '') - $(grep -c '' "$TMP/undo.tsv") ))
  [ $last -gt 0 ] && say "  Still in place: $last earlier change$([ $last -gt 1 ] && echo s) by this tool. Undo again to put back the next one."
  row=$(awk -F'\t' '$2=="1" {printf "%s%s", (n++ ? ", " : ""), $3}' "$TMP/others.tsv")
  [ -z "$row" ] || say "  Still in place, from other tools: $row. Undo each from its own card."
  if [ $rc = 0 ] && grep -qv "$(printf '\tapp\tmove aside ')" "$TMP/undo.tsv"; then say "  Next: restart the Mac to finish."
  elif [ $rc = 0 ]; then say "  Next: nothing more to do. It is back as it was."; fi
  return $rc
}

undo_one() {
  local id t st kind what from to ctime
  IFS="$(printf '\t')" read -r id t st kind what from to ctime <<EOF
$1
EOF
  say "  Undoing: $what ($(lower1 "$(when_txt "$t")"))"
  # trying these again can't help, so the next undo moves on to the change before
  if [ -e "$from" ]; then log_add "$id" "$(date +%s)" undone "$kind" "$what" "$from" "$to" "$ctime"; warn "something new is already at $from, so the old one was left in $to."; return 1; fi
  if [ ! -e "$to" ]; then log_add "$id" "$(date +%s)" undone "$kind" "$what" "$from" "$to" "$ctime"; warn "$(basename "$from") can't be put back: it is no longer in the Quarantine folder."; return 1; fi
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
  local rows t
  rows=$(log_latest); others > "$TMP/others.tsv"
  [ -n "$rows" ] || [ -s "$TMP/others.tsv" ] || say "  Unbrick has no change on record here that can be put back."
  [ -z "$rows" ] || printf '%s\n' "$rows" | while IFS="$(printf '\t')" read -r id t st kind what from to ctime; do
    say "  $(when_txt "$t"): $what [$st]"
  done
  if [ -s "$TMP/others.tsv" ]; then
    say "  Changes made by other Unbrick tools:"
    while IFS= read -r t; do say "    $(named "$t"). To undo it, $(printf '%s' "$t" | cut -f4)."; done < "$TMP/others.tsv"
  fi
  say "  Changes to phones, cards and consoles are undone from that tool's own card."
}

cmd_snapshots() {
  local before snaps s d t best=""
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
}

# ------------------------------------------------------------ main
if [ "$CMD" = undo ]; then cmd_undo; exit $?; fi
if [ "$CMD" = history ]; then cmd_history; exit 0; fi

[ "$CMD" = snapshots ] || say "Looking at what changed in the last $DAYS days and when problems began. This can take a minute."
collect_changes
collect_problems
correlate

if [ "$CMD" = snapshots ]; then cmd_snapshots; exit 0; fi
others > "$TMP/others.tsv"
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

# Act only on a strong link, still happening in the last day: a system-wide problem (kernel panic; not low
# memory, which any big app causes) that began after the change, or the crashing app is the thing that changed. Other links are only reported.
awk -F'\t' -v now="$NOW" 'now - $7 < 86400 {
    sig=$10; name=sig; sub(/^(crash|hang):/, "", name)
    strong = (sig=="kernel")
    if (!strong && name != sig && length(name) >= 3) { a=tolower($4); n=tolower(name); strong = index(a, n) > 0 }
    if (strong) print $1; else weak[$1]=1 }
  END { for (w in weak) print "weak\t" w }' "$TMP/blamed.tsv" > "$TMP/links.txt"
grep -v '^weak' "$TMP/links.txt" | sort -un > "$TMP/live.txt"

bad=0; acted=0; asked=0; could=0; by_hand=""; hand_kind=""; apple=0; earlier=0; again=0
while read -r b; do
  [ -n "$b" ] || continue
  ct=$(awk -F'\t' -v b="$b" '$1==b {print $2; exit}' "$TMP/blamed.tsv")
  # every start-up item and extension added within 10 minutes of that change came with it
  awk -F'\t' -v t="$ct" '$2=="C" && ($3=="launch") && $1 >= t - 600 && $1 <= t + 600 {print $1 "\t" $5}' "$EV" | sort -u > "$TMP/items.txt"
  while IFS="$(printf '\t')" read -r it p; do
    if already_moved "$p"; then earlier=1; t=$(log_latest | awk -F'\t' -v p="$p" '$3=="done" && $6==p {t=$2} END {print t}')
      awk -F'\t' -v b="$b" -v t="$t" '$1==b && $7 > t {f=1} END {exit !f}' "$TMP/blamed.tsv" && again=1
      [ "$CMD" = list ] || say "  $(basename "$p") was already moved aside earlier (Undo puts it back)"; continue; fi
    [ -e "$p" ] || continue
    could=1
    [ "$CMD" = auto ] || continue
    if [ "${MODE:-auto}" = ask ] && { : </dev/tty; } 2>/dev/null; then
      printf '  Move %s aside? [y/N] ' "$(basename "$p")" >/dev/tty; a=""; read -r a </dev/tty
      case "$a" in [yY]*) ;; *) say "  Move $(basename "$p") aside? -> no"; asked=1; continue ;; esac
    fi
    if move_aside "$p" launch "$it"; then acted=1; else bad=1; fi
  done < "$TMP/items.txt"
  awk -F'\t' -v t="$ct" '$2=="C" && ($3=="kext" || $3=="app") && $1 >= t - 600 && $1 <= t + 600 {print $3 "\t" $4}' "$EV" | sort -u > "$TMP/items.txt"
  while IFS="$(printf '\t')" read -r k x; do
    n=$(awk -F'\t' -v x="$x" '$4==x {print NR; exit}' "$TMP/changes.tsv")
    by_hand="$n"; hand_kind="$k"
    [ "$x" = "$(awk -F'\t' -v b="$b" '$1==b {print $4; exit}' "$TMP/blamed.tsv")" ] || say "  It came with: $x."
  done < "$TMP/items.txt"
  ck=$(awk -F'\t' -v b="$b" '$1==b {print $3; exit}' "$TMP/blamed.tsv")
  [ "$ck" = update ] && { apple=1; bad=1; }
done < "$TMP/live.txt"
[ -s "$TMP/live.txt" ] && cmd_snapshots
hand="type: sudo bash '$HERE/undo-mac.sh' move-aside $by_hand (Undo puts it back)."

if [ $acted = 1 ]; then say "  Next: restart the Mac and see if the trouble has gone. If anything looks worse, $(press Undo undo) to put it all back."
elif [ $bad = 1 ] && [ $could = 1 ] && [ "$CMD" = auto ]; then say "  Next: nothing was changed; the line above says why."
elif [ $asked = 1 ]; then say "  Next: nothing was changed."
elif [ $could = 1 ]; then say "  Next: $(press Fix auto) to move the start-up items that came with that change aside. They are kept, and Undo puts them back."
elif [ "$hand_kind" = app ]; then say "  Next: look for a newer version of that app. To take it away until there is one, $hand"
elif [ -n "$by_hand" ]; then say "  Next: to move that extension aside, $hand"
elif [ $apple = 1 ]; then say "  Next: a macOS update can't be taken back on its own. Install Apple's next update when it comes, or go back to an older backup."
elif [ $earlier = 1 ] && [ $again = 0 ]; then say "  Next: that change was already moved aside, and there has been no trouble since. Use the Mac as normal."
elif [ $earlier = 1 ]; then say "  Next: that change was already moved aside and the trouble goes on, so the cause is something else. Try Unbrick's Repair."
elif grep -q '^weak' "$TMP/links.txt"; then
  say "  Next: nothing was moved, because the timing may be a coincidence (what fails has no clear link to what changed). To move an item aside anyway, use its number from the list: sudo bash '$HERE/undo-mac.sh' move-aside N"
else
  fp=$(awk -F'\t' -v s="$SINCE" '$2=="P" && $1>=s {print $1}' "$EV" | sort -n | head -1)
  near=$(awk -F'\t' -v f="${fp:-0}" -v w="$WINDOW" '$2=="1" && f >= $1 && f - $1 <= w' "$TMP/others.tsv" | head -1)
  if [ -n "$near" ]; then say "  Next: $(printf '%s' "$near" | cut -f3) changed something just before the first problem. To undo that, $(printf '%s' "$near" | cut -f4)."
  elif [ -s "$TMP/blamed.tsv" ]; then say "  Next: nothing to undo. The trouble has not come back by itself since."
  elif [ -n "$fp" ]; then say "  Next: undoing a change is unlikely to help here. Try Unbrick's Repair instead."
  else say "  Next: nothing to do. No change here needs undoing."; fi
fi
[ "$CMD" = auto ] && exit $bad
exit 0
