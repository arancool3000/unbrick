#!/bin/bash
# Test "the stick finishes itself" (ScanAndFix/finish-stick.sh and finish-stick.ps1) against a web server on this
# computer that serves fake extras, on real FAT32 disk images (nothing is downloaded from the internet).
#
#   bash tests-selffinish.sh            on a Mac: the bash fetcher, then the PowerShell one (if pwsh is installed)
#   FETCHER=bash bash tests-selffinish.sh      only one of them (bash | pwsh)
#   bash tests-selffinish.sh --linux    also run the bash fetcher inside the Lima test VM "rstest" (Linux, python3)
#
# Covered: no network at all; virus definitions first, then by priority; a corrupted download (thrown away after
# two tries) and one damaged only once (fixed on the retry); a download cut off half-way (resumed in the same run);
# a fetch killed part-way (resumed on the next run); a stick that fills up during a download; a stick too small for
# an item; an item only for bigger sticks; FAT32's 4 GB limit (split into pieces, or left off); unsafe list entries
# and an unsafe archive; a second run downloads nothing; background mode returns at once and one copy runs;
# a read-only stick; a damaged list; selfcheck.py does not report downloaded extras as "added", but does report a
# file slipped in among them or a downloaded app changed afterwards; a newer app already on the stick is never
# replaced by the list's older one; "stop" ends a background download (so the stick can be ejected) and it carries on
# next time; no raw errors on screen.
VM=${VM:-rstest}
SRC="$(cd "$(dirname "$0")" && pwd)"
if [ "${1:-}" = --linux ]; then
  [ -n "${SKIPMAC:-}" ] || FETCHER=${FETCHER:-} bash "$0" || true
  echo; echo "== Linux (VM $VM) =="
  W=$(mktemp -d "${TMPDIR:-/tmp}/sftest.XXXXXX")
  for n in 1 2 3; do   # raw FAT32 images made here (the VM has no mkfs.vfat), loop-mounted inside the VM
    hdiutil create -quiet -size 48m -fs "MS-DOS FAT32" -volname "UBT$n" -layout NONE "$W/fat$n.dmg" &&
      hdiutil convert -quiet "$W/fat$n.dmg" -format UDTO -o "$W/fat$n" && mv "$W/fat$n.cdr" "$W/fat$n.img" || { echo "  could not make a FAT32 image"; exit 1; }
  done
  (cd "$SRC" && COPYFILE_DISABLE=1 tar --no-xattrs -cf "$W/src.tar" ScanAndFix/finish-stick.sh ScanAndFix/finish-stick.ps1 ScanAndFix/selfcheck.py ScanAndFix/components.json tests-selffinish.sh tests-selffinish-server.py)
  # the VM's /tmp is small and shared, so everything goes under /root/sftest (on the VM's disk) and is removed after
  limactl shell "$VM" -- sudo sh -c 'rm -rf /root/sftest && mkdir -p /root/sftest/tmp && chmod 777 /root/sftest /root/sftest/tmp' &&
    limactl copy "$W/src.tar" "$VM:/tmp/sf-src-$$.tar" &&
    limactl shell "$VM" -- sudo sh -c "mv /tmp/sf-src-$$.tar /root/sftest/src.tar" &&
    for n in 1 2 3; do   # one at a time through /tmp
      limactl copy "$W/fat$n.img" "$VM:/tmp/sf-fat-$$.img" && limactl shell "$VM" -- sudo sh -c "mv /tmp/sf-fat-$$.img /root/sftest/fat$n.img" || exit 1
    done
  rm -rf "$W"
  limactl shell "$VM" -- sudo KEEP="${KEEP:-}" bash -c 'B=/root/sftest; mkdir -p $B/src && tar -C $B/src -xf $B/src.tar 2>/dev/null && TMPDIR=$B/tmp FETCHER=bash FATIMG=$B/fat KEEP=$KEEP bash $B/src/tests-selffinish.sh; rc=$?; [ -n "$KEEP" ] || rm -rf $B; exit $rc'
  exit $?
fi

if [ -z "${FETCHER:-}" ]; then
  rc=0; FETCHER=bash bash "$0" || rc=1
  if command -v pwsh >/dev/null 2>&1; then echo; FETCHER=pwsh bash "$0" || rc=1
  else echo "  (pwsh not installed: the PowerShell fetcher was not tested here)"; fi
  exit $rc
fi

OS=$(uname -s)
T=$(mktemp -d "${TMPDIR:-/tmp}/sftest.XXXXXX"); T=$(cd "$T" && pwd -P)
PASS=0; FAIL=0
ok()  { echo "  PASS: $*"; PASS=$((PASS + 1)); }
bad() { echo "  FAIL: $*"; FAIL=$((FAIL + 1)); }
chk() { if eval "$2"; then ok "$1"; else bad "$1"; return 1; fi; }
fsize() { if [ "$OS" = Darwin ]; then stat -f %z "$1" 2>/dev/null || echo 0; else stat -c %s "$1" 2>/dev/null || echo 0; fi; }
sha() { if command -v sha256sum >/dev/null; then cat "$@" | sha256sum | cut -c1-64; else cat "$@" | shasum -a 256 | cut -c1-64; fi; }
STICKS=""; SRVPID=""
cleanup() {
  [ -n "$SRVPID" ] && { kill "$SRVPID"; wait "$SRVPID"; } 2>/dev/null
  pkill -f "$T/" 2>/dev/null
  if [ -n "${KEEP:-}" ]; then echo "  kept for a look: $T (sticks still attached)"; return; fi
  for m in $STICKS; do
    if [ "$OS" = Darwin ]; then hdiutil detach -force "$m" >/dev/null 2>&1; else umount "$m" 2>/dev/null || umount -l "$m" 2>/dev/null; fi
  done
  rm -rf "$T"
}
trap cleanup EXIT

N=0
NEW=""
make_stick() {   # sets NEW to the mount point of a fresh 48 MB FAT32 stick holding the stick's scripts
  N=$((N + 1)); local m="$T/stick$N"; mkdir -p "$m"; NEW=""
  if [ "$OS" = Darwin ]; then
    hdiutil create -quiet -size 48m -fs "MS-DOS FAT32" -volname "UBT$N" -layout MBRSPUD "$T/img$N.dmg" >/dev/null 2>&1 &&
      hdiutil attach -quiet -nobrowse -noverify -mountpoint "$m" "$T/img$N.dmg" >/dev/null 2>&1 || return 1
  else
    cp "${FATIMG}$N.img" "$T/img$N" && mount -o loop "$T/img$N" "$m" || return 1
  fi
  STICKS="$STICKS $m"
  mkdir -p "$m/ScanAndFix"
  cp "$SRC/ScanAndFix/finish-stick.sh" "$SRC/ScanAndFix/finish-stick.ps1" "$SRC/ScanAndFix/selfcheck.py" "$m/ScanAndFix/" 2>/dev/null
  NEW=$m
}
remount_ro() {
  if [ "$OS" = Darwin ]; then hdiutil detach -quiet "$1" && hdiutil attach -quiet -readonly -nobrowse -noverify -mountpoint "$1" "$2"
  else umount "$1" && mount -o loop,ro "$2" "$1"; fi
}

run() {   # run STICK ARGS... : the fetcher under test, screen output to $OUT
  local s=$1; shift
  if [ "$FETCHER" = pwsh ]; then
    local a=() x
    while [ $# -gt 0 ]; do
      case $1 in --background) a+=(-Background) ;; --quiet) a+=(-Quiet) ;; --only) a+=(-Only "$2"); shift ;;
        --manifest) a+=(-Manifest "$2"); shift ;; *) a+=("$1") ;; esac; shift
    done
    pwsh -NoLogo -NoProfile -NonInteractive -File "$s/ScanAndFix/finish-stick.ps1" -Stick "$s" "${a[@]}"
  else
    bash "$s/ScanAndFix/finish-stick.sh" --stick "$s" "$@"
  fi
}
RAW='curl: |Traceback|line [0-9]+:|No such file|command not found|Permission denied|osascript|syntax error|Exception|At .*char|CategoryInfo|FullyQualifiedErrorId|InvalidOperation|unbound variable|\.ps1:|\.sh:'
noraw() { if grep -qE "$RAW" "$1"; then bad "$2: raw error on screen: $(grep -E "$RAW" "$1" | head -2 | tr '\n' ' ')"; else ok "$2: no raw errors on screen"; fi; }

echo "== self-finishing stick: $FETCHER fetcher on $OS =="

# ---------- the fake extras and the web server ----------
D="$T/www"; mkdir -p "$D"
mk() { head -c "$2" /dev/urandom > "$D/$1"; }
mk app.bin 300000; mk cut.bin 2000000; mk bad.bin 500000; mk flaky.bin 400000; mk split.bin 5000000
mk bigskip.bin 2500000; mk slowres.bin 2000000; mk fill.bin 2000000; mk bg.bin 1000000; mk redir.bin 200000
python3 - "$D" <<'PY'
import os, sys, zipfile
d = sys.argv[1]
with zipfile.ZipFile(os.path.join(d, "tool.zip"), "w") as z:
    z.writestr("tool-1.0/run.exe", os.urandom(200000)); z.writestr("tool-1.0/docs/readme.txt", "hello")
with zipfile.ZipFile(os.path.join(d, "slip.zip"), "w") as z:
    z.writestr("ok.txt", "fine"); z.writestr("../../escaped.txt", "should never land outside")
PY
SRVLOG="$T/server.log"; : > "$SRVLOG"
python3 "$SRC/tests-selffinish-server.py" "$D" "$T/port" "$SRVLOG" 2>>"$T/server.err" &
SRVPID=$!
for i in 1 2 3 4 5 6 7 8 9 10; do [ -s "$T/port" ] && break; sleep 0.3; done
P=$(cat "$T/port" 2>/dev/null); [ -n "$P" ] || { echo "  test server did not start"; exit 1; }
U="http://127.0.0.1:$P"
S() { sha "$D/$1"; }; Z() { fsize "$D/$1"; }

# the fake virus-definition updater: records when it ran, then writes definitions
FC="$T/freshclam"; cat > "$FC" <<'EOF'
#!/bin/sh
conf=""; for a in "$@"; do case $a in --config-file=*) conf=${a#--config-file=} ;; esac; done
db=$(sed -n 's/^DatabaseDirectory //p' "$conf"); mirror=$(sed -n 's/^PrivateMirror //p' "$conf")
curl -s -o /dev/null "$mirror/mark/freshclam" || { echo "Can't connect to port 80 of host"; exit 62; }
mkdir -p "$db" && printf 'ClamAV-VDB:fake' > "$db/main.cvd" && printf 'ClamAV-VDB:fake' > "$db/daily.cvd" && echo "daily.cvd updated"
EOF
chmod +x "$FC"
export UNBRICK_FRESHCLAM="$FC" UNBRICK_FAT_LIMIT=2200000 UNBRICK_RETRY_WAIT=0 UNBRICK_STICK_BYTES=8000000000

manifest() {   # manifest FILE BASE-URL ONLINE-URL RESERVE COMPONENTS-JSON
  printf '{"schema":1,"reserve_mb":%s,"online_check":"%s","components":[%s]}\n' "$4" "$3" "$5" > "$1"
}
f() { printf '{"url":"%s","save_as":"%s","size":%s,"sha256":"%s"%s}' "$1" "$2" "$3" "$4" "${5:-}"; }
c() { printf '{"id":"%s","name":"%s","needed_for":"testing","priority":%s,"systems":"any"%s,"files":[%s]}' "$1" "$2" "$3" "${5:-}" "$4"; }
DEFS="{\"id\":\"virus-definitions\",\"name\":\"Virus definitions\",\"needed_for\":\"the virus scan\",\"priority\":1,\"method\":\"freshclam\",\"dest\":\"Tools/clamav-db\",\"mirror\":\"$U\",\"max_age_days\":3,\"size\":2000000}"
MAIN="$(c gone "Gone item" 2 "$(f "$U/files/nothere.bin" Tools/T/gone.bin 1000 "$(S app.bin)")"),$DEFS,\
$(c app "Fake app" 2 "$(f "$U/files/app.bin" Unbrick.exe "$(Z app.bin)" "$(S app.bin)")"),\
$(c tool "Fake zipped tool" 3 "{\"url\":\"$U/files/tool.zip\",\"size\":$(Z tool.zip),\"sha256\":\"$(S tool.zip)\",\"unpack\":\"zip\",\"strip\":1,\"into\":\"Tools/T/tool\",\"unpacked_size\":300000,\"check\":\"Tools/T/tool/run.exe\"}"),\
$(c cut "Cut-off download" 3 "$(f "$U/cut/cut.bin" Tools/T/cut.bin "$(Z cut.bin)" "$(S cut.bin)")"),\
$(c redir "Redirected download" 3 "$(f "$U/redirect/redir.bin" Tools/T/redir.bin "$(Z redir.bin)" "$(S redir.bin)")"),\
$(c bad "Always damaged" 4 "$(f "$U/bad/bad.bin" Tools/T/bad.bin "$(Z bad.bin)" "$(S bad.bin)")"),\
$(c flaky "Damaged once" 4 "$(f "$U/flaky/flaky.bin" Tools/T/flaky.bin "$(Z flaky.bin)" "$(S flaky.bin)")"),\
$(c huge "Too big for this stick" 5 "$(f "$U/files/huge.bin" Tools/T/huge.bin 200000000 "$(S app.bin)" ',"over_4gb":"split"')"),\
$(c split "Over the FAT32 limit, split" 6 "$(f "$U/files/split.bin" Tools/T/split.bin "$(Z split.bin)" "$(S split.bin)" ',"over_4gb":"split"')"),\
$(c bigskip "Over the FAT32 limit, left off" 6 "$(f "$U/files/bigskip.bin" Tools/T/bigskip.bin "$(Z bigskip.bin)" "$(S bigskip.bin)")"),\
$(c bigstick "Only on 16 GB sticks" 6 "$(f "$U/files/app.bin" Tools/T/bigstick.bin "$(Z app.bin)" "$(S app.bin)")" ',"min_stick_gb":16'),\
$(c evil "Not a secure address" 7 "$(f "http://example.com/x.bin" Tools/T/evil.bin 10 "$(S app.bin)")"),\
$(c escape "Escapes the stick" 7 "$(f "$U/files/app.bin" "Tools/../../escape.bin" "$(Z app.bin)" "$(S app.bin)")"),\
$(c nosum "No checksum" 7 "{\"url\":\"$U/files/app.bin\",\"save_as\":\"Tools/T/nosum.bin\",\"size\":$(Z app.bin)}"),\
$(c slip "Unsafe archive" 8 "{\"url\":\"$U/files/slip.zip\",\"size\":$(Z slip.zip),\"sha256\":\"$(S slip.zip)\",\"unpack\":\"zip\",\"into\":\"Tools/T/slip\",\"unpacked_size\":1000}")"

# ---------- 1. no network ----------
echo "-- 1. no internet at all"
make_stick || { echo "  could not make a FAT32 stick image"; exit 1; }; S1=$NEW
NOU="http://127.0.0.1:9"
manifest "$S1/ScanAndFix/components.json" "$NOU" "$NOU/" 0 "$(echo "$MAIN" | sed "s#$U#$NOU#g")"
t0=$(date +%s); run "$S1" fetch > "$T/o1" 2>&1; rc=$?; t1=$(date +%s)
chk "exits normally (code $rc)" '[ "$rc" = 0 ]'
chk "gives up quickly ($((t1 - t0)) s)" '[ $((t1 - t0)) -lt 30 ]'
chk "says there's no internet and repairs still run" 'grep -q "No internet" "$T/o1" && grep -qi "repairs still run" "$T/o1"'
chk "lists what's missing, by name" 'grep -q "Virus definitions" "$T/o1" && grep -q "Fake app" "$T/o1"'
chk "report on the stick says what's missing" 'grep -q "Missing" "$S1/Reports/stick-finishing.txt" && grep -q "internet" "$S1/Reports/stick-finishing.txt"'
chk "nothing was downloaded" '[ ! -e "$S1/Unbrick.exe" ] && [ ! -d "$S1/Tools/T" ]'
noraw "$T/o1" "no network"

# ---------- 2. a full first run ----------
echo "-- 2. first run with internet (48 MB FAT32 stick, pretending to be an 8 GB one)"
make_stick || exit 1; S2=$NEW
manifest "$S2/ScanAndFix/components.json" "$U" "$U/mark/online" 0 "$MAIN"
python3 "$S2/ScanAndFix/selfcheck.py" manifest --stick "$S2" > /dev/null 2>&1   # as the release zip would ship it
: > "$SRVLOG"
run "$S2" fetch > "$T/o2" 2>&1; rc=$?
chk "exits normally (code $rc)" '[ "$rc" = 0 ]'
chk "the stick is seen as FAT32" 'grep -q "FAT32" "$S2/Reports/stick-finishing.txt"'
G=$(grep '^GET' "$SRVLOG" | awk '{print $2}')
chk "virus definitions are fetched first" '[ "$(echo "$G" | head -1)" = /mark/freshclam ]'
chk "then by priority (the app before the priority-3 tools)" '[ "$(echo "$G" | grep -n -E "^/files/app.bin" | head -1 | cut -d: -f1)" -lt "$(echo "$G" | grep -n -E "^/files/tool.zip" | head -1 | cut -d: -f1)" ]'
chk "definitions in place" '[ -f "$S2/Tools/clamav-db/main.cvd" ] && [ -f "$S2/Tools/clamav-db/daily.cvd" ]'
chk "the app is in place and checks out" '[ "$(sha "$S2/Unbrick.exe")" = "$(S app.bin)" ]'
chk "the zipped tool is unpacked into its own folder (top folder removed)" '[ -f "$S2/Tools/T/tool/run.exe" ] && [ -f "$S2/Tools/T/tool/docs/readme.txt" ] && [ ! -e "$S2/.unbrick-finish/partial/tool"* ]'
chk "a download cut off half-way was resumed, not restarted" 'grep -q "^GET /cut/cut.bin bytes=[1-9]" "$SRVLOG" && [ "$(sha "$S2/Tools/T/cut.bin")" = "$(S cut.bin)" ]'
chk "a redirect to the real file is followed" '[ "$(sha "$S2/Tools/T/redir.bin")" = "$(S redir.bin)" ]'
chk "an always-damaged download is tried twice, then thrown away" '[ "$(grep -c "^GET /bad/bad.bin" "$SRVLOG")" = 2 ] && [ ! -e "$S2/Tools/T/bad.bin" ] && [ -z "$(ls "$S2/.unbrick-finish/partial/" 2>/dev/null | grep "^bad-")" ]'
chk "...and the report says so in plain words" 'grep -q "damaged twice" "$S2/Reports/stick-finishing.txt"'
chk "a download damaged once is fixed on the retry" '[ "$(sha "$S2/Tools/T/flaky.bin")" = "$(S flaky.bin)" ]'
chk "an item bigger than the free space is left off, others still fetched" 'grep -q "not enough room" "$S2/Reports/stick-finishing.txt" && ! grep -q "huge.bin" "$SRVLOG"'
chk "a file over the FAT32 limit marked splittable is stored in checked pieces" '[ -f "$S2/Tools/T/split.bin.001" ] && [ -f "$S2/Tools/T/split.bin.003" ] && [ ! -e "$S2/Tools/T/split.bin.004" ] && [ "$(sha "$S2"/Tools/T/split.bin.00?)" = "$(S split.bin)" ] && [ -f "$S2/Tools/T/split.bin.pieces.txt" ]'
chk "every piece is under the limit" '[ "$(fsize "$S2/Tools/T/split.bin.001")" -le 2200000 ]'
chk "a file over the FAT32 limit not marked splittable is left off" '[ ! -e "$S2/Tools/T/bigskip.bin" ] && ! grep -q bigskip "$SRVLOG" && grep -q "bigger than 4 GB" "$S2/Reports/stick-finishing.txt"'
chk "an item only for bigger sticks is left off on an 8 GB stick" '[ ! -e "$S2/Tools/T/bigstick.bin" ] && grep -q "sticks of 16 GB" "$S2/Reports/stick-finishing.txt"'
chk "a file the website no longer has is reported plainly" 'grep -q "no longer has this file" "$S2/Reports/stick-finishing.txt"'
chk "insecure address, escaping path and missing checksum are refused" '[ "$(grep -c "Can.t be added" "$S2/Reports/stick-finishing.txt")" = 3 ] && [ ! -e "$T/escape.bin" ] && [ ! -e "$S2/../escape.bin" ] && [ ! -e "$S2/Tools/T/nosum.bin" ]'
chk "an archive with unsafe names is not unpacked" '[ ! -d "$S2/Tools/T/slip" ] && [ ! -e "$T/escaped.txt" ] && [ ! -e "$S2/escaped.txt" ] && grep -q "unsafe file names" "$S2/Reports/stick-finishing.txt"'
chk "status for the app is valid JSON and not running" 'python3 -c "import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if d[\"running\"] is False and len(d[\"items\"])==16 else 1)" "$S2/.unbrick-finish/status.json"'
chk "no half-finished files left beside the real ones" '[ -z "$(find "$S2/Tools" "$S2/Unbrick.exe" -name "*.more" -o -name "*.tmp" 2>/dev/null)" ]'
python3 "$S2/ScanAndFix/selfcheck.py" verify --stick "$S2" > "$T/sc" 2>&1; rc=$?
chk "selfcheck doesn't call the downloaded extras 'added' files (code $rc)" '[ "$rc" = 0 ] && ! grep -q "added" "$T/sc"'
noraw "$T/o2" "first run"

echo "-- 3. second run"
: > "$SRVLOG"; run "$S2" fetch > "$T/o3" 2>&1
chk "nothing already there is downloaded again" '! grep -qE "^GET /(files/app|files/tool|cut|flaky|redirect|files/split|mark/freshclam)" "$SRVLOG"'
chk "the ones that failed are tried again" 'grep -q "^GET /bad/bad.bin" "$SRVLOG"'
run "$S2" status > "$T/o3b" 2>&1
chk "status lists ready and missing items" 'grep -q "Ready *Fake app" "$T/o3b" && grep -q "Always damaged" "$T/o3b"'
chk "...and why the last try didn't work" 'grep -A1 "Always damaged" "$T/o3b" | grep -q "Last try: the download arrived damaged twice"'
noraw "$T/o3" "second run"; noraw "$T/o3b" "status"

echo "-- 3b. selfcheck still notices files added among the extras"
printf 'not from the archive' > "$S2/Tools/T/tool/evil.exe"
cp "$S2/Unbrick.exe" "$T/app.keep"; printf 'X' | dd of="$S2/Unbrick.exe" bs=1 seek=100 conv=notrunc 2>/dev/null
python3 "$S2/ScanAndFix/selfcheck.py" verify --stick "$S2" > "$T/sc2" 2>&1; rc=$?
chk "a file slipped into a downloaded tool's folder is reported as added (code $rc)" '[ "$rc" = 1 ] && grep -q "added: Tools/T/tool/evil.exe" "$T/sc2"'
chk "a downloaded app changed afterwards is reported too" 'grep -q "added: Unbrick.exe" "$T/sc2"'
chk "...but the untouched extras still aren't" '! grep -qE "added: Tools/T/(tool/run.exe|cut.bin|split.bin)" "$T/sc2"'
rm -f "$S2/Tools/T/tool/evil.exe"; cp "$T/app.keep" "$S2/Unbrick.exe"

echo "-- 4. stopped part-way (power cut / stick pulled), then started again"
make_stick || exit 1; S3=$NEW
manifest "$S3/ScanAndFix/components.json" "$U" "$U/mark/online" 0 "$(c slowres "Slow download" 3 "$(f "$U/slow/slowres.bin" Tools/T/slowres.bin "$(Z slowres.bin)" "$(S slowres.bin)")")"
run "$S3" fetch > "$T/o4" 2>&1 &
RP=$!; disown "$RP" 2>/dev/null   # it is killed on purpose below; no job notice please
for i in $(seq 1 60); do p=$(ls "$S3"/.unbrick-finish/partial/slowres-* 2>/dev/null | head -1); [ -n "$p" ] && [ "$(fsize "$p")" -gt 300000 ] && break; sleep 0.2; done
pkill -9 -P "$RP" 2>/dev/null; kill -9 "$RP" 2>/dev/null; pkill -9 -f "slow/slowres.bin" 2>/dev/null
sleep 0.5; p=$(ls "$S3"/.unbrick-finish/partial/slowres-* 2>/dev/null | head -1); h=$(fsize "$p")
chk "the part already downloaded is kept ($h bytes)" '[ -n "$p" ] && [ "$h" -gt 0 ] && [ "$h" -lt 2000000 ]'
: > "$SRVLOG"; run "$S3" fetch > "$T/o4b" 2>&1
chk "the next run carries on from there (asks for bytes $h onwards)" 'grep -q "^GET /slow/slowres.bin bytes=$h-" "$SRVLOG"'
chk "...and the finished file checks out" '[ "$(sha "$S3/Tools/T/slowres.bin")" = "$(S slowres.bin)" ]'
chk "the stale lock from the stopped run didn't block it" '! grep -q "already" "$T/o4b"'
noraw "$T/o4b" "resume"

echo "-- 5. background mode"
rm -rf "$S3/Tools/T" "$S3/.unbrick-finish"
manifest "$S3/ScanAndFix/components.json" "$U" "$U/mark/online" 0 "$(c bg "Background item" 3 "$(f "$U/slow/bg.bin" Tools/T/bg.bin "$(Z bg.bin)" "$(S bg.bin)")")"
: > "$SRVLOG"
t0=$(date +%s); run "$S3" fetch --background > "$T/o5" 2>&1; t1=$(date +%s)
sleep 1; run "$S3" fetch --background > "$T/o5b" 2>&1
chk "returns at once ($((t1 - t0)) s), so a repair isn't kept waiting" '[ $((t1 - t0)) -le 5 ] && grep -q "background" "$T/o5"'
for i in $(seq 1 100); do [ -f "$S3/Tools/T/bg.bin" ] && [ ! -d "$S3/.unbrick-finish/lock" ] && break; sleep 0.3; done
chk "finishes by itself in the background" '[ "$(sha "$S3/Tools/T/bg.bin")" = "$(S bg.bin)" ]'
chk "only one copy downloads, however often it's started" '[ "$(grep -c "^GET /slow/bg.bin" "$SRVLOG")" = 1 ]' || grep "bg.bin" "$SRVLOG" | sed 's/^/      /'
noraw "$T/o5" "background"; noraw "$T/o5b" "background twice"

echo "-- 6. the stick fills up during a download"
rm -rf "$S3/Tools/T" "$S3/.unbrick-finish"
manifest "$S3/ScanAndFix/components.json" "$U" "$U/mark/online" 0 "$(c fill "Fills the stick" 3 "$(f "$U/slow/fill.bin" Tools/T/fill.bin "$(Z fill.bin)" "$(S fill.bin)")")"
run "$S3" fetch > "$T/o6" 2>&1 &
RP=$!
for i in $(seq 1 60); do p=$(ls "$S3"/.unbrick-finish/partial/fill-* 2>/dev/null | head -1); [ -n "$p" ] && [ "$(fsize "$p")" -gt 200000 ] && break; sleep 0.2; done
dd if=/dev/zero of="$S3/filler" bs=65536 2>/dev/null   # something else fills the stick
wait "$RP"
chk "the report says the stick filled up" 'grep -q "filled up" "$S3/Reports/stick-finishing.txt"'
chk "the half download is removed, giving the space back" '[ -z "$(ls "$S3"/.unbrick-finish/partial/ 2>/dev/null)" ] && [ ! -e "$S3/Tools/T/fill.bin" ]'
noraw "$T/o6" "stick fills up"
rm -f "$S3/filler"

echo "-- 6b. a newer app already on the stick; stopping a background download"
rm -rf "$S3/Tools/T" "$S3/.unbrick-finish"
head -c 1234 /dev/urandom > "$S3/Unbrick.exe"; h0=$(sha "$S3/Unbrick.exe")
manifest "$S3/ScanAndFix/components.json" "$U" "$U/mark/online" 0 "$(c app "Fake app" 2 "$(f "$U/files/app.bin" Unbrick.exe "$(Z app.bin)" "$(S app.bin)")"),$(c slowres "Slow download" 3 "$(f "$U/slow/slowres.bin" Tools/T/slowres.bin "$(Z slowres.bin)" "$(S slowres.bin)")")"
: > "$SRVLOG"
run "$S3" fetch --background > "$T/o6b" 2>&1
for i in $(seq 1 60); do p=$(ls "$S3"/.unbrick-finish/partial/slowres-* 2>/dev/null | head -1); [ -n "$p" ] && [ "$(fsize "$p")" -gt 200000 ] && break; sleep 0.2; done
run "$S3" stop > "$T/o6c" 2>&1
sleep 0.5; p=$(ls "$S3"/.unbrick-finish/partial/slowres-* 2>/dev/null | head -1); h=$(fsize "$p")
chk "stop says the stick can be ejected now" 'grep -q "can be ejected" "$T/o6c"'
chk "...and the background download really stopped" '! pgrep -f "$S3/ScanAndFix/finish-stick" >/dev/null && [ ! -d "$S3/.unbrick-finish/lock" ]'
sleep 1
chk "...keeping what it had downloaded ($h bytes)" '[ "$h" -gt 0 ] && [ "$h" -lt "$(Z slowres.bin)" ] && [ "$(fsize "$p")" = "$h" ]'
chk "...and the app is told it's no longer running" 'python3 -c "import json,sys; sys.exit(0 if json.load(open(sys.argv[1]))[\"running\"] is False else 1)" "$S3/.unbrick-finish/status.json"'
run "$S3" stop > "$T/o6e" 2>&1
chk "stop with nothing running says so plainly" 'grep -q "Nothing is downloading" "$T/o6e"'
run "$S3" fetch > "$T/o6d" 2>&1
chk "a newer app already on the stick is kept, not swapped for the list's older one" '[ "$(sha "$S3/Unbrick.exe")" = "$h0" ] && ! grep -q "^GET /files/app.bin" "$SRVLOG"'
chk "the stopped download carries on and finishes" 'grep -q "^GET /slow/slowres.bin bytes=$h-" "$SRVLOG" && [ "$(sha "$S3/Tools/T/slowres.bin")" = "$(S slowres.bin)" ]'
noraw "$T/o6b" "stop: start"; noraw "$T/o6c" "stop"; noraw "$T/o6e" "stop twice"; noraw "$T/o6d" "after stop"
rm -f "$S3/Unbrick.exe"

echo "-- 7. damaged list, read-only stick"
echo '{"schema":1, "components": [ {"id": ' > "$S3/ScanAndFix/components.json"
run "$S3" fetch > "$T/o7" 2>&1; rc=$?
chk "a damaged list is reported plainly (code $rc)" '[ "$rc" = 0 ] && grep -q "can.t be read" "$T/o7"'
noraw "$T/o7" "damaged list"
manifest "$S3/ScanAndFix/components.json" "$U" "$U/mark/online" 0 "$(c app "Fake app" 2 "$(f "$U/files/app.bin" Unbrick.exe "$(Z app.bin)" "$(S app.bin)")")"
remount_ro "$S3" "$T/img3$([ "$OS" = Darwin ] && echo .dmg)"
run "$S3" status > "$T/o7b" 2>&1; rc1=$?
run "$S3" fetch > "$T/o7c" 2>&1; rc2=$?
chk "a read-only stick still shows what's missing" '[ "$rc1" = 0 ] && grep -q "Fake app" "$T/o7b"'
chk "...and says plainly it can't add anything" '[ "$rc2" = 0 ] && grep -q "can.t be written" "$T/o7c"'
noraw "$T/o7b" "read-only status"; noraw "$T/o7c" "read-only fetch"

echo
echo "  $FETCHER on $OS: $PASS passed, $FAIL failed"
[ "$FAIL" = 0 ]
