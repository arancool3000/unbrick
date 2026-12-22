#!/bin/bash
# Unbrick: the stick finishes itself (Mac, Linux, Raspberry Pi, and the rescue system).
#
# A stick copied from a phone holds only what fits in a small download. The first time it runs on a computer with
# internet, this fetches the rest from the official sources listed in ScanAndFix/components.json, most important
# first (virus definitions first). Every file is checked against its official SHA-256 and only put in place once it
# is complete and checked, so a repair that is already running is never disturbed: it uses the new files next time.
# Broken downloads carry on where they stopped. With no internet nothing is downloaded and the missing items are listed.
#
#   bash finish-stick.sh                      what's on the stick and what's missing (changes nothing)
#   bash finish-stick.sh plan                 what would be downloaded now, and what doesn't fit
#   bash finish-stick.sh fetch                download what's missing, in priority order
#   bash finish-stick.sh fetch --background   the same, quietly in the background at low priority
#   bash finish-stick.sh stop                 stop a background download (so the stick can be ejected); it carries on next time
# Options: --stick PATH, --manifest FILE, --only ID (one item), --quiet
# Results: Reports/stick-finishing.txt (plain English) and .unbrick-finish/status.json (for the app).
# A file already on the stick is never replaced, even if it differs from the list (it may be a newer version
# from a release); only missing files are added. Stick space: files over 4 GB are split into pieces (or skipped)
# on FAT32 sticks; on small sticks the most important items that fit are chosen and the rest are listed.
# Works with bash 3.2 (every Mac) and Linux.
# For tests only: UNBRICK_FS, UNBRICK_FAT_LIMIT, UNBRICK_STICK_BYTES, UNBRICK_RESERVE_MB, UNBRICK_FRESHCLAM,
#   UNBRICK_RETRY_WAIT.
export LC_ALL=C COPYFILE_DISABLE=1
PATH="${PATH:+$PATH:}/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
SELF="$(cd "$(dirname "$0")" 2>/dev/null && pwd)/$(basename "$0")"
STICK=""; MANIFEST=""; CMD=status; BG=0; QUIET=0; ONLY=""
while [ $# -gt 0 ]; do
  case $1 in
    status|plan|fetch|stop) CMD=$1 ;;
    --background) BG=1; CMD=fetch ;;
    --quiet) QUIET=1 ;;
    --stick) STICK=${2:-}; shift ;;
    --manifest) MANIFEST=${2:-}; shift ;;
    --only) ONLY=${2:-}; shift ;;
    -h|--help|help) sed -n '2,22p' "$SELF" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown choice: $1. Use: status, plan, fetch [--background], or stop"; exit 2 ;;
  esac
  [ $# -gt 0 ] && shift
done
[ -n "$STICK" ] || STICK=${UNBRICK_STICK:-$(cd "$(dirname "$SELF")/.." 2>/dev/null && pwd)}
STICK=$(cd "$STICK" 2>/dev/null && pwd)
say() { [ "$QUIET" = 1 ] || printf '%s\n' "$*"; }
if [ -z "$STICK" ] || [ ! -d "$STICK/ScanAndFix" ]; then
  say "This doesn't look like an Unbrick stick (there's no ScanAndFix folder), so nothing was checked."; exit 0
fi
[ -n "$MANIFEST" ] || MANIFEST="$STICK/ScanAndFix/components.json"
OS=$(uname -s 2>/dev/null)
case $OS in Darwin) HOST=mac ;; *) HOST=linux ;; esac
have() { command -v "$1" >/dev/null 2>&1; }

# ---------- working folder (on the stick, so a download carries on next time, even on another computer) ----------
WORK="$STICK/.unbrick-finish"; CANWRITE=1; TMPWORK=""
if ! { mkdir -p "$WORK/partial" && : > "$WORK/.w" && rm -f "$WORK/.w"; } 2>/dev/null; then
  CANWRITE=0; TMPWORK=$(mktemp -d "${TMPDIR:-/tmp}/unbrick-finish.XXXXXX" 2>/dev/null)
  if [ -z "$TMPWORK" ]; then say "The stick can't be written to and this computer has no room for a temporary file, so nothing was checked."; exit 0; fi
  WORK=$TMPWORK
fi
LOG="$WORK/log.txt"
if [ -f "$LOG" ] && [ "$(wc -c < "$LOG" 2>/dev/null | tr -d ' ')" -gt 2000000 ] 2>/dev/null; then mv -f "$LOG" "$LOG.old" 2>/dev/null; fi
exec 2>>"$LOG"            # technical messages go to the log on the stick, never onto the screen
echo "---- $(date '+%F %T') $CMD on $HOST" >&2
RDIR="$STICK/Reports"; mkdir -p "$RDIR" 2>/dev/null
REPORT="$RDIR/stick-finishing.txt"; [ "$CANWRITE" = 1 ] || REPORT="$WORK/stick-finishing.txt"
STATUS="$WORK/status.json"
WAIT=${UNBRICK_RETRY_WAIT:-3}

# ---------- small helpers ----------
fsize() { local s; if [ "$OS" = Darwin ]; then s=$(stat -f %z "$1" 2>/dev/null); else s=$(stat -c %s "$1" 2>/dev/null); fi; echo "${s:-0}"; }
fmtime() { local s; if [ "$OS" = Darwin ]; then s=$(stat -f %m "$1" 2>/dev/null); else s=$(stat -c %Y "$1" 2>/dev/null); fi; echo "${s:-0}"; }
human() { awk -v b="${1:-0}" 'BEGIN{ if (b>=1e9) printf "%.1f GB", b/1e9; else if (b>=1e6) printf "%d MB", (b+5e5)/1e6; else if (b>=1e3) printf "%d KB", (b+500)/1e3; else printf "%d bytes", b }'; }
sha_of() {   # SHA-256 of one file, or of several files joined end to end (a file stored in pieces)
  if have sha256sum; then cat "$@" | sha256sum | cut -c1-64
  elif have shasum; then cat "$@" | shasum -a 256 | cut -c1-64
  elif have openssl; then cat "$@" | openssl dgst -sha256 | sed 's/^.*= *//'
  fi
}
gone() { [ ! -d "$STICK/ScanAndFix" ]; }   # unplugged: stop, or folders would be made where the stick used to be
GONE_WHY="the stick was unplugged; it carries on next time"
jesc() { printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'; }
machine_id() { { hostname 2>/dev/null || uname -n; } | cksum | cut -d' ' -f1; }
MID=$(machine_id)

# ---------- the stick: room, size, format ----------
stick_space() {   # -> "TOTAL FREE" in bytes
  df -Pk "$STICK" 2>/dev/null | awk 'NR==2 { printf "%.0f %.0f\n", $2*1024, $4*1024 }'
}
stick_fs() {
  if [ -n "${UNBRICK_FS:-}" ]; then echo "$UNBRICK_FS"; return; fi
  local mp t=""
  if [ "$OS" = Darwin ]; then
    mp=$(df -P "$STICK" 2>/dev/null | awk 'NR==2 { s=$6; for (i=7;i<=NF;i++) s=s" "$i; print s }')
    t=$(mount | awk -v m=" on $mp (" 'index($0,m) { s=substr($0, index($0,m)+length(m)); split(s, a, ","); print a[1]; exit }')
  else
    have findmnt && t=$(findmnt -n -o FSTYPE -T "$STICK" 2>/dev/null | head -1)
    [ -n "$t" ] || t=$(stat -f -c %T "$STICK" 2>/dev/null)
  fi
  echo "${t:-unknown}"
}
FS=$(stick_fs); FS_LC=$(printf '%s' "$FS" | tr 'A-Z' 'a-z')
case $FS_LC in msdos|vfat|fat|fat12|fat16|fat32|msdosfs) ISFAT=1; FSNAME=FAT32 ;; exfat) ISFAT=0; FSNAME=exFAT ;; *) ISFAT=0; FSNAME=$FS ;; esac
FAT_LIMIT=${UNBRICK_FAT_LIMIT:-4294967295}
set -- $(stick_space); TOTAL=${UNBRICK_STICK_BYTES:-${1:-0}}; FREE0=${2:-0}

# ---------- read the list of extras ----------
JXA='function run(argv){ObjC.import("Foundation");var s=$.NSString.stringWithContentsOfFileEncodingError(argv[0],$.NSUTF8StringEncoding,null);
var m=JSON.parse(ObjC.unwrap(s));function c(v){if(v===null||v===undefined||v==="")return "-";if(v===true)return "1";if(v===false)return "0";
if(Array.isArray(v))v=v.join(",");return String(v).replace(/[\t\r\n]/g," ");}
var ck=["id","name","needed_for","priority","systems","method","dest","mirror","max_age_days","min_stick_gb","size"];
var fk=["url","save_as","size","sha256","unpack","into","strip","unpacked_size","check","over_4gb"];
var o=[["M",c(m.schema),c(m.reserve_mb),c(m.online_check)].join("\t")];
(m.components||[]).forEach(function(k,i){o.push(["C",i].concat(ck.map(function(x){return c(k[x]);})).join("\t"));
(k.files||[]).forEach(function(f){o.push(["F",i].concat(fk.map(function(x){return c(f[x]);})).join("\t"));});});return o.join("\n");}'
PY='import json,sys
def c(v):
    if v is None or v == "": return "-"
    if v is True: return "1"
    if v is False: return "0"
    if isinstance(v, list): v = ",".join(str(x) for x in v)
    return str(v).replace("\t"," ").replace("\r"," ").replace("\n"," ")
m = json.load(open(sys.argv[1], encoding="utf-8"))
ck = ["id","name","needed_for","priority","systems","method","dest","mirror","max_age_days","min_stick_gb","size"]
fk = ["url","save_as","size","sha256","unpack","into","strip","unpacked_size","check","over_4gb"]
o = ["\t".join(["M", c(m.get("schema")), c(m.get("reserve_mb")), c(m.get("online_check"))])]
for i, k in enumerate(m.get("components") or []):
    o.append("\t".join(["C", str(i)] + [c(k.get(x)) for x in ck]))
    for f in k.get("files") or []:
        o.append("\t".join(["F", str(i)] + [c(f.get(x)) for x in fk]))
print("\n".join(o))'
JQ='def c: if . == null or . == "" then "-" elif type == "boolean" then (if . then "1" else "0" end)
 elif type == "array" then (map(tostring) | join(",")) else (tostring | gsub("[\t\r\n]"; " ")) end;
(["M", (.schema|c), (.reserve_mb|c), (.online_check|c)] | join("\t")),
((.components // []) | to_entries[] | .key as $i | .value as $k |
  ((["C", ($i|tostring)] + ([$k.id,$k.name,$k.needed_for,$k.priority,$k.systems,$k.method,$k.dest,$k.mirror,$k.max_age_days,$k.min_stick_gb,$k.size] | map(c))) | join("\t")),
  (($k.files // [])[] | (["F", ($i|tostring)] + ([.url,.save_as,.size,.sha256,.unpack,.into,.strip,.unpacked_size,.check,.over_4gb] | map(c))) | join("\t")))'
TSV="$WORK/manifest.tsv"
read_manifest() {
  [ -f "$MANIFEST" ] || return 1
  if [ "$OS" = Darwin ] && osascript -l JavaScript -e "$JXA" "$MANIFEST" > "$TSV" 2>>"$LOG"; then return 0; fi
  if [ "$OS" != Darwin ] && have python3 && python3 -I -c "$PY" "$MANIFEST" > "$TSV" 2>>"$LOG"; then return 0; fi
  if have jq && jq -r "$JQ" "$MANIFEST" > "$TSV" 2>>"$LOG"; then return 0; fi
  if [ "$OS" = Darwin ] && xcode-select -p >/dev/null 2>&1 && python3 -I -c "$PY" "$MANIFEST" > "$TSV" 2>>"$LOG"; then return 0; fi
  return 1
}

# Checks on the list itself: an item that fails one is ignored (and named in the report), never downloaded.
is_num() { case $1 in ''|*[!0-9]*) return 1 ;; esac; return 0; }
safe_url() {
  case $1 in https://?*) ;; http://127.0.0.1[:/]*|http://localhost[:/]*) ;; *) return 1 ;; esac   # http only for tests on this computer
  case $1 in *[\ \"\'\`\$\\\<\>\|\;]*) return 1 ;; esac
  return 0
}
safe_rel() {   # a place on the stick an extra may be put: under Tools/, or an app file at the top. Never the repair scripts.
  case $1 in ''|/*|*..*|*\\*|*//*|*:*|*/) return 1 ;; esac
  case $1 in *[!A-Za-z0-9._/+\ -]*) return 1 ;; esac
  case $1 in Tools/?*) return 0 ;; */*) return 1 ;; *.exe|*.zip) return 0 ;; esac
  return 1
}
safe_into() {   # a folder that an archive replaces as a whole: its own folder at least two levels under Tools/
  safe_rel "$1" || return 1
  case $1 in Tools/*/?*) ;; *) return 1 ;; esac
  case $1 in Tools/clamav-db|Tools/clamav-db/*|Tools/Mac/clamav|Tools/Mac/clamav/*|Tools/Windows/clamav|Tools/Windows/clamav/*|Tools/Linux/clamav-*) return 1 ;; esac
  return 0
}

NC=0; NF=0; RESERVE_MB=300; ONLINE_URL=https://github.com
load_manifest() {
  local t a b c d e f g h i j k l
  read_manifest || return 1
  while IFS=$'\t' read -r t a b c d e f g h i j k l; do
    [ "$a" = - ] && a=""; [ "$b" = - ] && b=""; [ "$c" = - ] && c=""; [ "$d" = - ] && d=""; [ "$e" = - ] && e=""
    [ "$f" = - ] && f=""; [ "$g" = - ] && g=""; [ "$h" = - ] && h=""; [ "$i" = - ] && i=""; [ "$j" = - ] && j=""
    [ "$k" = - ] && k=""; [ "$l" = - ] && l=""
    case $t in
      M) is_num "$b" && RESERVE_MB=$b; [ -n "$c" ] && safe_url "$c" && ONLINE_URL=$c ;;
      C) C_ID[$a]=$b; C_NAME[$a]=${c:-$b}; C_FOR[$a]=$d; C_PRI[$a]=$e; C_SYS[$a]=${f:-any}; C_METHOD[$a]=${g:-files}
         C_DEST[$a]=$h; C_MIRROR[$a]=$i; C_AGE[$a]=$j; C_MIN[$a]=$k; C_SIZE[$a]=$l; C_NFILES[$a]=0; C_BAD[$a]=""
         C_STATE[$a]=""; C_NOTE[$a]=""; C_ACT[$a]=""; C_NEED[$a]=0
         [ $((a + 1)) -gt "$NC" ] && NC=$((a + 1)) ;;
      F) F_C[$NF]=$a; F_URL[$NF]=$b; F_SAVE[$NF]=$c; F_SIZE[$NF]=$d; F_SHA[$NF]=$(printf '%s' "$e" | tr 'A-F' 'a-f')
         F_UNPACK[$NF]=$f; F_INTO[$NF]=$g; F_STRIP[$NF]=$h; F_USIZE[$NF]=$i; F_CHECK[$NF]=$j; F_BIG[$NF]=$k; F_SPLIT[$NF]=0
         C_NFILES[$a]=$(( ${C_NFILES[$a]:-0} + 1 )); NF=$((NF + 1)) ;;
    esac
  done < "$TSV"
  local x y
  x=0; while [ "$x" -lt "$NC" ]; do
    case ${C_ID[$x]} in ''|*[!a-z0-9-]*) C_BAD[$x]="its name in the list is not valid" ;; esac
    is_num "${C_PRI[$x]}" || C_PRI[$x]=9
    is_num "${C_SIZE[$x]}" || C_SIZE[$x]=0
    if [ "${C_METHOD[$x]}" = freshclam ]; then
      safe_rel "${C_DEST[$x]}" || C_BAD[$x]="its folder in the list is not allowed"
      case ${C_MIRROR[$x]} in ''|database.clamav.net) ;; http://127.0.0.1:*|http://localhost:*) ;; *) C_BAD[$x]="its download server in the list is not ClamAV's" ;; esac
    elif [ "${C_METHOD[$x]}" != files ]; then C_BAD[$x]="the list asks for a download method this stick doesn't know"
    elif [ "${C_NFILES[$x]}" = 0 ]; then C_BAD[$x]="the list has no files for it"
    fi
    x=$((x + 1))
  done
  y=0; while [ "$y" -lt "$NF" ]; do
    x=${F_C[$y]}; local why=""
    safe_url "${F_URL[$y]}" || why="a download address in the list is not a secure official one"
    is_num "${F_SIZE[$y]}" && [ "${F_SIZE[$y]}" -gt 0 ] || why="a file in the list has no size"
    case ${F_SHA[$y]} in *[!0-9a-f]*|'') why="a file in the list has no checksum" ;; esac
    [ ${#F_SHA[$y]} -eq 64 ] || why="a file in the list has no checksum"
    if [ "${F_UNPACK[$y]}" = zip ]; then
      safe_into "${F_INTO[$y]}" || why="a folder in the list is not allowed"
      [ -z "${F_CHECK[$y]}" ] || safe_rel "${F_CHECK[$y]}" || why="a folder in the list is not allowed"
      is_num "${F_USIZE[$y]}" || F_USIZE[$y]=$(( ${F_SIZE[$y]:-0} * 3 ))
    elif [ -n "${F_UNPACK[$y]}" ]; then why="the list asks for an unpacking method this stick doesn't know"
    else safe_rel "${F_SAVE[$y]}" || why="a place on the stick in the list is not allowed"; F_USIZE[$y]=0
    fi
    [ -n "$why" ] && [ -z "${C_BAD[$x]}" ] && C_BAD[$x]=$why
    y=$((y + 1))
  done
  return 0
}

# ---------- what is already on the stick ----------
part_name() { printf '%s/partial/%s-%s' "$WORK" "${C_ID[${F_C[$1]}]}" "$(printf '%s' "${F_SHA[$1]}" | cut -c1-16)"; }
piece_count() { echo $(( ( ${F_SIZE[$1]} + PIECE - 1 ) / PIECE )); }
PIECE=$(( FAT_LIMIT - FAT_LIMIT % 1048576 )); [ "$PIECE" -gt 0 ] || PIECE=$FAT_LIMIT
pieces_present() {   # a file stored as name.001, name.002, ... (too big for FAT32 in one piece)
  local j=$1 n k tot=0 p
  [ -f "$STICK/${F_SAVE[$j]}.001" ] || return 1
  n=$(piece_count "$j"); k=1
  while [ "$k" -le "$n" ]; do p="$STICK/${F_SAVE[$j]}.$(printf %03d "$k")"; [ -f "$p" ] || return 1; tot=$((tot + $(fsize "$p"))); k=$((k + 1)); done
  [ "$tot" = "${F_SIZE[$j]}" ]
}
file_present() {
  local j=$1 c
  if [ "${F_UNPACK[$j]}" = zip ]; then
    c=${F_CHECK[$j]}
    if [ -n "$c" ]; then [ -e "$STICK/$c" ]; else [ -d "$STICK/${F_INTO[$j]}" ] && [ -n "$(ls -A "$STICK/${F_INTO[$j]}" 2>/dev/null)" ]; fi
    return
  fi
  # a file already there counts, whatever its size: it may be a newer version that came with the stick (the phone
  # zip carries the latest app), and putting the list's older one over it would undo that. Only empty files are refilled.
  [ -f "$STICK/${F_SAVE[$j]}" ] && [ "$(fsize "$STICK/${F_SAVE[$j]}")" -gt 0 ] && return 0
  pieces_present "$j"
}
partial_have() {   # bytes already downloaded towards file j
  local j=$1 p tot=0 f
  p=$(part_name "$j")
  for f in "$p" "$p".[0-9][0-9][0-9]; do [ -f "$f" ] && tot=$((tot + $(fsize "$f"))); done
  echo "$tot"
}
DEFS_MARK=""
defs_state() {   # missing | stale | ready
  local x=$1 d="$STICK/${C_DEST[$1]}" t=0 f m
  { [ -f "$d/main.cvd" ] || [ -f "$d/main.cld" ]; } && { [ -f "$d/daily.cvd" ] || [ -f "$d/daily.cld" ]; } || { echo missing; return; }
  for f in "$d/daily.cvd" "$d/daily.cld" "$WORK/definitions-checked"; do [ -f "$f" ] && { m=$(fmtime "$f"); [ "$m" -gt "$t" ] && t=$m; }; done
  is_num "${C_AGE[$x]}" || C_AGE[$x]=7
  if [ $(( ( $(date +%s) - t ) / 86400 )) -ge "${C_AGE[$x]}" ]; then echo stale; else echo ready; fi
}
host_rank() { case ",${C_SYS[$1]}," in *,any,*|*,$HOST,*) echo 0 ;; *) echo 1 ;; esac; }

ORDER=""
survey() {   # sets C_STATE (ready / stale / missing / broken) and the order to fetch in
  local x j lines=""
  x=0; while [ "$x" -lt "$NC" ]; do
    if [ -n "${C_BAD[$x]}" ]; then C_STATE[$x]=broken; C_NOTE[$x]="Can't be added: $(printf '%s' "${C_BAD[$x]}")."
    elif [ "${C_METHOD[$x]}" = freshclam ]; then C_STATE[$x]=$(defs_state "$x")
    else
      C_STATE[$x]=ready
      j=0; while [ "$j" -lt "$NF" ]; do
        [ "${F_C[$j]}" = "$x" ] && ! file_present "$j" && C_STATE[$x]=missing
        j=$((j + 1)); done
    fi
    case ${C_STATE[$x]} in   # why the last try didn't work, kept on the stick for the next look
      missing|stale) [ -f "$WORK/notes/${C_ID[$x]}" ] && C_NOTE[$x]="Last try: $(head -1 "$WORK/notes/${C_ID[$x]}")" ;;
      *) rm -f "$WORK/notes/${C_ID[$x]}" 2>/dev/null ;;
    esac
    if [ -z "$ONLY" ] || [ "$ONLY" = "${C_ID[$x]}" ]; then lines="$lines${C_PRI[$x]} $(host_rank "$x") $x
"; fi
    x=$((x + 1))
  done
  ORDER=$(printf '%s' "$lines" | sort -n -k1,1 -k2,2 -k3,3 | awk '{print $3}')
}

# ---------- choose what fits ----------
plan() {   # sets C_ACT (fetch / skip / none) and a plain reason for anything skipped
  local free x j need keep min big
  free=$(( FREE0 - ${UNBRICK_RESERVE_MB:-$RESERVE_MB} * 1000000 ))
  for x in $ORDER; do
    C_ACT[$x]=none
    case ${C_STATE[$x]} in missing|stale) ;; *) continue ;; esac
    min=${C_MIN[$x]}
    if is_num "$min" && [ "$min" -gt 0 ] && [ "$TOTAL" -lt $(( min * 900000000 )) ]; then
      C_ACT[$x]=skip; C_NOTE[$x]="Left off: only for sticks of $min GB or more."; continue
    fi
    if [ "${C_METHOD[$x]}" = freshclam ]; then
      need=${C_SIZE[$x]}; [ "${C_STATE[$x]}" = stale ] && need=$(( need / 4 )); keep=$need
    else
      need=0; keep=0; big=""
      j=0; while [ "$j" -lt "$NF" ]; do
        if [ "${F_C[$j]}" = "$x" ] && ! file_present "$j"; then
          F_SPLIT[$j]=0
          if [ "$ISFAT" = 1 ] && [ "${F_UNPACK[$j]}" != zip ] && [ "${F_SIZE[$j]}" -gt "$FAT_LIMIT" ]; then
            if [ "${F_BIG[$j]}" = split ]; then F_SPLIT[$j]=1; else big=1; fi
          fi
          need=$(( need + ${F_SIZE[$j]} - $(partial_have "$j") + ${F_USIZE[$j]:-0} ))
          if [ "${F_UNPACK[$j]}" = zip ]; then keep=$(( keep + ${F_USIZE[$j]} )); else keep=$(( keep + ${F_SIZE[$j]} )); fi
        fi
        j=$((j + 1)); done
      if [ -n "$big" ]; then
        C_ACT[$x]=skip; C_NOTE[$x]="Left off: a file in it is bigger than 4 GB, which this stick's format ($FSNAME) can't hold."; continue
      fi
    fi
    C_NEED[$x]=$need
    if [ "$need" -gt "$free" ]; then
      C_ACT[$x]=skip
      if [ "$free" -gt 0 ]; then C_NOTE[$x]="Left off: not enough room on the stick (needs $(human "$need"), $(human "$free") free)."
      else C_NOTE[$x]="Left off: the stick is full."; fi
      continue
    fi
    C_ACT[$x]=fetch; free=$(( free - keep ))
  done
}

# ---------- status for the app, report for people ----------
RUNNING=0; ONLINE=unknown
state_word() {
  case $1 in ready|done) echo "Ready" ;; stale) echo "Old" ;; working) echo "Getting" ;; failed) echo "Not yet" ;;
    broken) echo "Problem" ;; *) echo "Missing" ;; esac
}
write_status() {
  [ "$CANWRITE" = 1 ] || return 0
  local x j first=1 tmp="$STATUS.tmp" r="$REPORT.tmp" sz
  {
    printf '{"updated":"%s","running":%s,"online":"%s","host":"%s",' "$(date '+%Y-%m-%dT%H:%M:%S')" \
      "$([ "$RUNNING" = 1 ] && echo true || echo false)" "$ONLINE" "$HOST"
    printf '"stick":{"total":%s,"free":%s,"format":"%s"},"items":[' "${TOTAL:-0}" "$(set -- $(stick_space); echo "${2:-0}")" "$(jesc "$FSNAME")"
    for x in $ORDER; do
      [ "$first" = 1 ] || printf ','; first=0
      sz=${C_SIZE[$x]}; [ "${C_METHOD[$x]}" = files ] && { sz=0; j=0; while [ "$j" -lt "$NF" ]; do [ "${F_C[$j]}" = "$x" ] && sz=$((sz + ${F_SIZE[$j]})); j=$((j+1)); done; }
      printf '{"id":"%s","name":"%s","priority":%s,"state":"%s","size":%s,"needed_for":"%s","note":"%s"}' \
        "$(jesc "${C_ID[$x]}")" "$(jesc "${C_NAME[$x]}")" "${C_PRI[$x]}" "${C_STATE[$x]:-missing}" "${sz:-0}" \
        "$(jesc "${C_FOR[$x]}")" "$(jesc "${C_NOTE[$x]}")"
    done
    printf ']}\n'
  } > "$tmp" && mv -f "$tmp" "$STATUS"
  {
    echo "Unbrick: extras on this stick ($(date '+%d %b %Y %H:%M'), checked on a $( [ "$HOST" = mac ] && echo Mac || echo Linux computer ))"
    echo
    local missing=0 ok=0
    for x in $ORDER; do
      case ${C_STATE[$x]} in ready|done) ok=$((ok + 1)); printf '  Ready     %s\n' "${C_NAME[$x]}" ;; esac
    done
    for x in $ORDER; do
      case ${C_STATE[$x]} in ready|done) continue ;; esac
      missing=$((missing + 1))
      printf '  %-9s %s' "$(state_word "${C_STATE[$x]}")" "${C_NAME[$x]}"
      [ -n "${C_FOR[$x]}" ] && printf ', for %s' "${C_FOR[$x]}"
      printf '\n'
      [ -n "${C_NOTE[$x]}" ] && printf '            %s\n' "${C_NOTE[$x]}"
    done
    echo
    if [ "$missing" = 0 ]; then echo "Everything is on the stick."
    else
      echo "Repairs work without these; only the parts named above wait for them."
      [ "$ONLINE" = no ] && echo "Connect this computer to the internet and start Unbrick again to add them."
      [ "$RUNNING" = 1 ] && echo "Still downloading in the background. If the computer says the stick is in use when you eject it, that's this download: stop it first (finish-stick stop), or wait. It carries on next time."
    fi
    echo "Stick: $(human "$(set -- $(stick_space); echo "${2:-0}")") free of $(human "$TOTAL") ($FSNAME)."
  } > "$r" && mv -f "$r" "$REPORT"
}

# ---------- downloading ----------
DL_WHY=""
curl_opts() {   # $1 = url
  case $1 in https://*) echo "--proto =https --proto-redir =https" ;; *) echo "--proto =http --proto-redir =http" ;; esac
}
ACT=""
classify() {   # curl exit code + HTTP code -> ACT = retry | restart | stop (DL_WHY says why for stop)
  local rc=$1 code=$2 f
  ACT=retry
  gone && { DL_WHY=$GONE_WHY; ACT=stop; return; }
  case $rc in
    18|28|52|55|56|92|16|8) ACT=retry ;;
    33|36) ACT=restart ;;
    22) case $code in
          416) ACT=restart ;;
          404|410) DL_WHY="the official website no longer has this file (the stick's list needs an update)"; ACT=stop ;;
          408|425|429|500|502|503|504) ACT=retry ;;
          *) DL_WHY="the official website refused the download (error $code); it will be tried again next time"; ACT=stop ;;
        esac ;;
    23) f=$(set -- $(stick_space); echo "${2:-0}")
        if [ "$f" -lt 50000000 ]; then DL_WHY="the stick filled up, so the download was stopped and its space given back"
        else DL_WHY="the stick couldn't be written to (it may be locked or failing)"; fi; ACT=stop ;;
    5|6|7) DL_WHY="the internet connection or the website isn't reachable right now; it carries on next time"; ACT=stop ;;
    63) DL_WHY="the file on the website is bigger than expected, so it wasn't trusted"; ACT=stop ;;
    35|51|53|54|58|59|60|64|66|77|80|82|83|90|91) DL_WHY="a secure connection to the website couldn't be made (check this computer's date and time)"; ACT=stop ;;
  esac
}
grab() {   # grab URL FILE EXPECTED [START]: get the bytes of a file (or of one piece starting at START), resuming
  local url=$1 out=$2 want=$3 start=${4:-} have rc code tries=0 opts more end
  opts=$(curl_opts "$url")
  while [ "$tries" -lt 5 ]; do
    tries=$((tries + 1))
    [ -L "$out" ] && rm -f "$out"   # a planted link must never send the download somewhere else
    have=$(fsize "$out"); [ -f "$out" ] || have=0
    [ "$have" -gt "$want" ] && { rm -f "$out"; have=0; }
    [ "$have" = "$want" ] && return 0
    if [ -z "$start" ]; then
      echo "+ get $url from byte $have" >&2
      code=$(curl -sS -L --fail $opts -A "Unbrick-stick" --connect-timeout 20 --speed-time 60 --speed-limit 500 \
        --max-filesize $((want + 1)) -C - -o "$out" -w '%{http_code}' "$url" 2>>"$LOG"); rc=$?
    else
      end=$(( start + want - 1 )); more="$out.more"; rm -f "$more"
      echo "+ get $url bytes $((start + have))-$end" >&2
      if [ "$have" = 0 ]; then
        code=$(curl -sS -L --fail $opts -A "Unbrick-stick" --connect-timeout 20 --speed-time 60 --speed-limit 500 \
          -r "$start-$end" -o "$out" -w '%{http_code}' "$url" 2>>"$LOG"); rc=$?
      else
        code=$(curl -sS -L --fail $opts -A "Unbrick-stick" --connect-timeout 20 --speed-time 60 --speed-limit 500 \
          -r "$((start + have))-$end" -o "$more" -w '%{http_code}' "$url" 2>>"$LOG"); rc=$?
        if [ "$rc" = 0 ] || [ -s "$more" ]; then
          if [ "$code" = 206 ]; then cat "$more" >> "$out" || { rm -f "$more"; DL_WHY="the stick filled up, so the download was stopped and its space given back"; rm -f "$out"; return 1; }
          else rm -f "$out"; fi
        fi
        rm -f "$more"
      fi
      [ "$rc" = 0 ] && [ "$code" != 206 ] && { rm -f "$out"; DL_WHY="the website won't send this file in pieces, and it's too big for this stick's format in one"; return 1; }
    fi
    echo "  curl exit $rc, HTTP $code, now $(fsize "$out") of $want bytes" >&2
    if [ "$rc" = 0 ]; then
      have=$(fsize "$out")
      [ "$have" = "$want" ] && return 0
      [ "$have" -gt "$want" ] && { rm -f "$out"; DL_WHY="the file on the website is bigger than expected, so it wasn't trusted"; return 1; }
      sleep "$WAIT"; continue
    fi
    classify "$rc" "$code"
    case $ACT in
      stop) case $rc in 23|63) rm -f "$out" ;; esac; return 1 ;;
      restart) rm -f "$out" ;;
      *) sleep "$WAIT" ;;
    esac
  done
  DL_WHY="the download kept breaking off; what was downloaded is kept and it carries on next time"
  return 1
}
unpack_zip() {   # unpack_zip FILE-INDEX ZIP: unpack beside the stick's tools, then swap it in as a whole
  local j=$1 zip=$2 x=${F_C[$1]} stage src dest names n top
  stage="$WORK/unpack/${C_ID[$x]}"; rm -rf "$stage"; mkdir -p "$stage" || { DL_WHY="the stick couldn't be written to"; return 1; }
  if have unzip; then names=$(unzip -Z1 "$zip" 2>>"$LOG")
  elif have python3; then names=$(python3 -I -c 'import sys,zipfile; print("\n".join(zipfile.ZipFile(sys.argv[1]).namelist()))' "$zip" 2>>"$LOG")
  else names=""; fi
  if [ -z "$names" ] && ! { [ "$OS" = Darwin ] && have ditto; }; then DL_WHY="this computer has no tool to unpack it; it will be unpacked on another computer"; return 1; fi
  if printf '%s\n' "$names" | grep -q -E '^/|^\.\.(/|$)|/\.\.(/|$)|\\|^[A-Za-z]:'; then
    rm -f "$zip"; rm -rf "$stage"; DL_WHY="the downloaded archive contains unsafe file names, so it was not unpacked"; return 1
  fi
  if have unzip; then unzip -q -o "$zip" -d "$stage" >>"$LOG" 2>&1
  elif have python3; then python3 -I -m zipfile -e "$zip" "$stage" >>"$LOG" 2>&1
  else ditto -x -k "$zip" "$stage" >>"$LOG" 2>&1; fi
  [ $? = 0 ] || { rm -rf "$stage"; DL_WHY="it couldn't be unpacked (the stick may be full)"; return 1; }
  src=$stage
  if [ "${F_STRIP[$j]}" = 1 ]; then   # the archive's one top folder becomes the tool's folder (Mac "._" side files aside)
    n=$(ls -A "$stage" | grep -v '^\._' | wc -l | tr -d ' ')
    top=$(ls -A "$stage" | grep -v '^\._' | head -1)
    [ "$n" = 1 ] && [ -d "$stage/$top" ] && src="$stage/$top"
  fi
  dest="$STICK/${F_INTO[$j]}"
  mkdir -p "$(dirname "$dest")" && rm -rf "$dest" && mv "$src" "$dest" || { rm -rf "$stage"; DL_WHY="it couldn't be put in place on the stick"; return 1; }
  rm -rf "$stage"; rm -f "$zip"
  record_unpacked "$j"
  return 0
}
record_unpacked() {   # fingerprints of what an archive unpacked, so selfcheck.py can tell them from files added later
  local j=$1 list rel
  list="$WORK/unpacked/$(basename "$(part_name "$j")").sha256"
  mkdir -p "$WORK/unpacked" || return 0
  ( cd "$STICK" && find "${F_INTO[$j]}" -type f ! -name '._*' 2>/dev/null | while IFS= read -r rel; do
      printf '%s  %s\n' "$(sha_of "$rel")" "$rel"; done ) > "$list.tmp" && mv -f "$list.tmp" "$list"
  return 0
}
place() {   # place FILE-INDEX: move a checked download to its place on the stick
  local j=$1 p n k d
  gone && { DL_WHY=$GONE_WHY; return 1; }
  p=$(part_name "$j")
  if [ "${F_UNPACK[$j]}" = zip ]; then unpack_zip "$j" "$p"; return; fi
  d="$STICK/${F_SAVE[$j]}"; mkdir -p "$(dirname "$d")" || { DL_WHY="the stick couldn't be written to"; return 1; }
  [ -L "$d" ] && rm -f "$d"
  if [ "${F_SPLIT[$j]}" = 1 ]; then
    n=$(piece_count "$j"); k=1
    while [ "$k" -le "$n" ]; do mv -f "$p.$(printf %03d "$k")" "$d.$(printf %03d "$k")" || { DL_WHY="it couldn't be put in place on the stick"; return 1; }; k=$((k + 1)); done
    { echo "$(basename "$d") was too big for this stick's format (FAT32 holds files up to 4 GB), so it is stored in $n pieces."
      echo "To use it, join the pieces on a computer with room:"
      echo "  Mac or Linux:  cat \"$(basename "$d")\".0* > \"$(basename "$d")\""
      printf '  Windows:       copy /b '; k=1; while [ "$k" -le "$n" ]; do [ "$k" -gt 1 ] && printf '+'; printf '"%s.%03d"' "$(basename "$d")" "$k"; k=$((k + 1)); done
      printf ' "%s"\n' "$(basename "$d")"; } > "$d.pieces.txt"
    return 0
  fi
  sync "$p" 2>/dev/null   # on the stick for real before it counts as there (unplugging too soon leaves empty files)
  mv -f "$p" "$d" || { DL_WHY="it couldn't be put in place on the stick"; return 1; }
}
get_file() {   # download, check, place one file. Returns 1 with DL_WHY set.
  local j=$1 p round=0 n k start len; local -a files
  p=$(part_name "$j")
  while [ "$round" -lt 2 ]; do
    round=$((round + 1)); DL_WHY=""
    if [ "${F_SPLIT[$j]}" = 1 ]; then
      if [ "$(partial_have "$j")" = 0 ]; then   # will the website send pieces at all?
        local code; code=$(curl -sS -L $(curl_opts "${F_URL[$j]}") -A "Unbrick-stick" --connect-timeout 20 -r 0-0 -o /dev/null -w '%{http_code}' "${F_URL[$j]}" 2>>"$LOG")
        [ "$code" = 206 ] || { DL_WHY="it's too big for this stick's format in one piece, and the website won't send it in pieces"; return 1; }
      fi
      n=$(piece_count "$j"); k=1; files=()   # a list, because the stick's name or folder can have spaces in it
      while [ "$k" -le "$n" ]; do
        start=$(( (k - 1) * PIECE )); len=$PIECE; [ $((start + len)) -gt "${F_SIZE[$j]}" ] && len=$(( ${F_SIZE[$j]} - start ))
        grab "${F_URL[$j]}" "$p.$(printf %03d "$k")" "$len" "$start" || return 1
        files[$k]="$p.$(printf %03d "$k")"; k=$((k + 1))
      done
      [ "$(sha_of "${files[@]}")" = "${F_SHA[$j]}" ] && { place "$j"; return; }
      rm -f "${files[@]}"
    else
      grab "${F_URL[$j]}" "$p" "${F_SIZE[$j]}" || return 1
      [ "$(sha_of "$p")" = "${F_SHA[$j]}" ] && { place "$j"; return; }
      rm -f "$p"
    fi
    echo "  checksum mismatch for ${F_URL[$j]} (round $round)" >&2
    DL_WHY="the download arrived damaged twice, so it was thrown away; it will be tried again next time"
  done
  return 1
}

find_freshclam() {   # sets FC and the environment it needs; the stick's own updater first
  FC=""
  if [ -n "${UNBRICK_FRESHCLAM:-}" ]; then FC=$UNBRICK_FRESHCLAM; return 0; fi
  local home m
  m=$(uname -m 2>/dev/null); case $m in arm64) m=aarch64 ;; amd64) m=x86_64 ;; esac
  if [ "$OS" = Darwin ]; then home="$STICK/Tools/Mac/clamav"; else home="$STICK/Tools/Linux/clamav-$m"; fi
  if [ -f "$home/bin/freshclam" ]; then
    FC="$home/bin/freshclam"
    [ -d "$home/etc/certs" ] && export CVD_CERTS_DIR="$home/etc/certs"
    if [ "$OS" = Darwin ]; then export DYLD_FALLBACK_LIBRARY_PATH="$home/lib"; else export LD_LIBRARY_PATH="$home/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"; fi
    return 0
  fi
  have freshclam && FC=$(command -v freshclam)
  [ -n "$FC" ]
}
get_definitions() {   # the virus definitions change every day: ClamAV's own updater fetches them and checks their signature
  local x=$1 db="$STICK/${C_DEST[$1]}" conf="$WORK/freshclam.conf" out="$WORK/freshclam.out" rc pid w
  find_freshclam || { DL_WHY="the stick's virus scanner for this kind of computer is missing, so they'll be fetched on another computer"; return 1; }
  mkdir -p "$db" || { DL_WHY="the stick couldn't be written to"; return 1; }
  { printf 'DatabaseDirectory %s\n' "$db"
    case ${C_MIRROR[$x]} in http://*) printf 'PrivateMirror %s\n' "${C_MIRROR[$x]}" ;; *) printf 'DatabaseMirror database.clamav.net\n' ;; esac
    printf 'DatabaseOwner %s\n' "$(id -un 2>/dev/null || echo root)"
    printf 'ConnectTimeout 30\nMaxAttempts 3\n'; } > "$conf"
  chmod +x "$FC" 2>/dev/null
  "$FC" --config-file="$conf" --stdout > "$out" 2>&1 &
  pid=$!; w=0
  while kill -0 "$pid" 2>/dev/null; do sleep 2; w=$((w + 2)); [ "$w" -ge 1800 ] && { kill "$pid" 2>/dev/null; break; }; done
  wait "$pid"; rc=$?
  cat "$out" >> "$LOG"
  if [ "$rc" = 0 ] || [ "$rc" = 1 ]; then : > "$WORK/definitions-checked"; rm -f "$out"; return 0; fi
  if [ "$w" -ge 1800 ]; then DL_WHY="the download took too long and was stopped; it carries on next time"
  elif grep -qiE "cool-down|429|rate limit|too many" "$out"; then DL_WHY="ClamAV's server asked us to wait; they'll be fetched in a few hours"
  elif grep -qiE "resolve|can't connect|connection|timeout|timed out|no servers" "$out"; then DL_WHY="ClamAV's server isn't reachable right now; it carries on next time"
  elif grep -qiE "space|can't create|can't write|permission|read-only" "$out"; then DL_WHY="they couldn't be saved on the stick (full or locked?)"
  else DL_WHY="ClamAV's updater couldn't fetch them right now; it will try again next time"; fi
  rm -f "$out"
  return 1
}

# ---------- one at a time ----------
LOCKED=0
take_lock() {
  local L="$WORK/lock" pid t m now
  if mkdir "$L" 2>/dev/null; then echo "$$ $(date +%s) $MID" > "$L/owner"; LOCKED=1; return 0; fi
  read -r pid t m < "$L/owner" 2>/dev/null
  now=$(date +%s)
  if [ -z "$pid" ] && [ $(( now - $(fmtime "$L") )) -lt 30 ]; then return 1; fi   # another one is just starting
  if [ "$m" = "$MID" ] && is_num "$pid" && ps -p "$pid" >/dev/null 2>&1 && [ $(( now - ${t:-0} )) -lt 43200 ]; then return 1; fi
  rm -rf "$L"; mkdir "$L" 2>/dev/null || return 1
  echo "$$ $(date +%s) $MID" > "$L/owner"; LOCKED=1; return 0
}
lock_busy() {
  local L="$WORK/lock" pid t m
  [ -d "$L" ] || return 1
  read -r pid t m < "$L/owner" 2>/dev/null
  [ "$m" = "$MID" ] && is_num "$pid" && ps -p "$pid" >/dev/null 2>&1 && [ $(( $(date +%s) - ${t:-0} )) -lt 43200 ]
}
kids() { ps -A -o pid= -o ppid= 2>/dev/null | awk -v p="$1" '$2 == p { print $1 }'; }
kill_tree() { local c; for c in $(kids "$1"); do kill_tree "$c" "$2"; done; kill "-$2" "$1" 2>/dev/null; }   # a download runs a few levels down
stop_fetch() {   # stop a download running in the background on this computer, so the stick can be ejected
  local L="$WORK/lock" pid t m c i=0
  [ -d "$L" ] || { say "Nothing is downloading in the background."; return 0; }
  read -r pid t m < "$L/owner" 2>/dev/null
  if ! { [ "$m" = "$MID" ] && is_num "$pid" && ps -p "$pid" -o command= 2>/dev/null | grep -q finish-stick; }; then
    say "Nothing is downloading in the background."; return 0
  fi
  kill -TERM "$pid" 2>/dev/null || { say "The background download couldn't be stopped from here (the administrator started it). It's safe to wait for it."; return 0; }
  for c in $(kids "$pid"); do kill_tree "$c" TERM; done   # its download too (curl, freshclam), so it lets go of the stick at once
  while [ "$i" -lt 20 ] && ps -p "$pid" >/dev/null 2>&1; do sleep 0.5; i=$((i + 1)); done
  if ps -p "$pid" >/dev/null 2>&1; then kill_tree "$pid" KILL; sleep 0.5; fi
  ps -p "$pid" >/dev/null 2>&1 || rm -rf "$L"
  say "Stopped the background download. The stick can be ejected now; it carries on next time."
}
finish() { [ "$LOCKED" = 1 ] && rm -rf "$WORK/lock"; [ -n "$TMPWORK" ] && rm -rf "$TMPWORK"; }
trap finish EXIT
trap 'RUNNING=0; for x in $ORDER; do [ "${C_STATE[$x]}" = working ] && { C_STATE[$x]=failed; C_NOTE[$x]="Stopped part-way; it carries on next time."; }; done; write_status; exit 0' INT TERM HUP

# ---------- go ----------
if [ "$CMD" = stop ]; then stop_fetch; CMD=status; QUIET=1; fi
if ! load_manifest; then
  say "The stick's list of extras (ScanAndFix/components.json) can't be read, so nothing was added. Repairs still work."
  echo "manifest unreadable: $MANIFEST" >&2; exit 0
fi
if [ -n "$ONLY" ]; then
  found=""; x=0; while [ "$x" -lt "$NC" ]; do [ "${C_ID[$x]}" = "$ONLY" ] && found=1; x=$((x + 1)); done
  [ -n "$found" ] || { say "There's no extra called \"$ONLY\" in the stick's list."; exit 0; }
fi
survey; plan

show_list() {
  local x
  for x in $ORDER; do
    case ${C_STATE[$x]} in
      ready) say "  Ready      ${C_NAME[$x]}" ;;
      *) case ${C_ACT[$x]} in
           fetch) say "  To get     ${C_NAME[$x]} ($(human "${C_NEED[$x]}"))$( [ "${C_STATE[$x]}" = stale ] && echo ', an update')"
                  [ -n "${C_NOTE[$x]}" ] && say "             ${C_NOTE[$x]}" ;;
           *) say "  $(printf '%-10s' "$(state_word "${C_STATE[$x]}")") ${C_NAME[$x]}"; [ -n "${C_NOTE[$x]}" ] && say "             ${C_NOTE[$x]}" ;;
         esac ;;
    esac
  done
  say "  Stick: $(human "$FREE0") free of $(human "$TOTAL") ($FSNAME)."
}
todo=""; for x in $ORDER; do [ "${C_ACT[$x]}" = fetch ] && todo="$todo $x"; done
nothing() {   # nothing to download: say so, and whether some extras can't go on this stick at all
  local x n=0
  for x in $ORDER; do [ "${C_ACT[$x]}" = skip ] && n=$((n + 1)); done
  if [ "$n" = 0 ]; then say "Nothing to download: everything is already on the stick."
  else say "Nothing to download now. $n extra(s) can't go on this stick (too little room, or too big for its format); Reports/stick-finishing.txt says which."; fi
}

if [ "$CMD" != fetch ]; then
  say "Unbrick extras on this stick:"
  show_list
  [ "$CMD" = plan ] && [ -z "$todo" ] && say "  Nothing to download now."
  [ "$CMD" = status ] && [ -n "$todo" ] && say "  To add them: bash \"$SELF\" fetch"
  write_status; exit 0
fi

if [ "$CANWRITE" != 1 ]; then
  say "The stick can't be written to (it may be locked or full), so nothing can be added. Repairs still run."; exit 0
fi
if [ -z "$todo" ]; then
  write_status; nothing; exit 0
fi

if [ "$BG" = 1 ]; then   # hand over to a quiet, low-priority copy and return at once, so repairs start now
  if lock_busy; then say "The stick is already fetching its extras in the background."; exit 0; fi
  NICE="nice -n 19"; have ionice && NICE="ionice -c 3 nice -n 19"
  # shellcheck disable=SC2086
  nohup $NICE bash "$SELF" fetch --quiet --stick "$STICK" --manifest "$MANIFEST" ${ONLY:+--only "$ONLY"} </dev/null >/dev/null 2>&1 &
  say "Missing extras are being downloaded in the background. Repairs can start now; they use the new files next time."
  exit 0
fi

if ! take_lock; then say "The stick is already fetching its extras (another window is doing it)."; exit 0; fi
# look again now that this copy has the stick to itself: another copy may have finished some of it meanwhile
survey; plan
todo=""; for x in $ORDER; do [ "${C_ACT[$x]}" = fetch ] && todo="$todo $x"; done
[ -n "$todo" ] || { write_status; nothing; exit 0; }
# partial downloads left by an older list are of no use any more
for f in "$WORK"/partial/*; do
  [ -e "$f" ] || continue
  keep=""; j=0; while [ "$j" -lt "$NF" ]; do case $f in "$(part_name "$j")"|"$(part_name "$j")".[0-9][0-9][0-9]) keep=1 ;; esac; j=$((j + 1)); done
  [ -n "$keep" ] || rm -f "$f"
done

if curl -sS -I -o /dev/null --connect-timeout 8 --max-time 15 "$ONLINE_URL" 2>>"$LOG" || [ $? = 22 ]; then ONLINE=yes; else ONLINE=no; fi
if [ "$ONLINE" = no ]; then
  for x in $todo; do C_NOTE[$x]="Needs the internet."; done
  write_status
  say "No internet connection, so nothing was downloaded. Repairs still run with what's on the stick."
  say "Missing for now:"
  for x in $todo; do say "  - ${C_NAME[$x]}$( [ -n "${C_FOR[$x]}" ] && echo " (for ${C_FOR[$x]})")"; done
  exit 0
fi

RUNNING=1
say "Getting what's missing, most important first. Repairs don't wait for this."
n_ok=0; n_bad=0
for x in $todo; do
  gone && { say "The stick was unplugged, so the download stopped. It carries on next time."; exit 0; }
  C_STATE[$x]=working; C_NOTE[$x]=""; write_status
  say "  ${C_NAME[$x]} ($(human "${C_NEED[$x]}"))..."
  ok=1
  if [ "${C_METHOD[$x]}" = freshclam ]; then get_definitions "$x" || ok=0
  else
    j=0; while [ "$j" -lt "$NF" ]; do
      if [ "${F_C[$j]}" = "$x" ] && ! file_present "$j"; then get_file "$j" || { ok=0; break; }; fi
      j=$((j + 1)); done
  fi
  gone && continue
  if [ "$ok" = 1 ]; then C_STATE[$x]=done; C_NOTE[$x]="Downloaded and checked."; n_ok=$((n_ok + 1)); say "    done, checked"
    rm -f "$WORK/notes/${C_ID[$x]}"
  else C_STATE[$x]=failed; C_NOTE[$x]="Not added yet: $DL_WHY."; n_bad=$((n_bad + 1)); say "    not added yet: $DL_WHY"
    mkdir -p "$WORK/notes" && printf '%s (%s).\n' "$DL_WHY" "$(date '+%d %b %H:%M')" > "$WORK/notes/${C_ID[$x]}"; fi
  write_status
done
gone && { say "The stick was unplugged, so the download stopped. It carries on next time."; exit 0; }
RUNNING=0; write_status
say "Finished: $n_ok added$( [ "$n_bad" -gt 0 ] && echo ", $n_bad to try again next time"). Details: Reports/stick-finishing.txt"
exit 0
