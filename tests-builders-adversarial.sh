#!/bin/bash
# Adversarial tests for build-mac.sh: can it ever write to a drive it shouldn't?
#   bash tests-builders-adversarial.sh
# Nothing real is written. build-mac.sh runs against a pretend stick "disk91": stand-in diskutil, dd, sudo,
# newfs_exfat and df send every write for /dev/rdisk91 into a sparse file, refuse any other /dev/ output, and
# never pass a mounting/erasing diskutil command to the real one. The pretend stick can turn into an internal
# drive at a chosen moment (as if the stick were pulled and another disk took its number).
# Needs Ventoy's Linux package (ventoy-1.1.19-linux.tar.gz) in downloads/ or $UNBRICK_DOWNLOADS.
HERE=$(cd "$(dirname "$0")" && pwd); cd "$HERE" || exit 1
PASS=0; FAIL=0
ok()  { PASS=$((PASS+1)); echo "  ok    $*"; }
bad() { FAIL=$((FAIL+1)); echo "  FAIL  $*"; }
T=$(mktemp -d "${TMPDIR:-/tmp}/unbrick-adv.XXXXXX"); trap 'rm -rf "$T"' EXIT
VT="${UNBRICK_DOWNLOADS:-$HERE/downloads}/ventoy-1.1.19-linux.tar.gz"
[ -f "$VT" ] || { echo "needs $VT"; exit 1; }

SECTORS=31266816; BYTES=$((SECTORS * 512)); P1BYTES=$(( (SECTORS - 65536 - 1 - 2048 + 1) * 512 ))

world() {   # fresh pretend world in $W
  W="$T/w$1"; rm -rf "$W"; mkdir -p "$W/bin" "$W/here" "$W/dl" "$W/mnt" "$W/tmp"
  cp build-mac.sh "$W/here/"
  printf 'x' > "$W/dl/tiny.bin"
  echo "16 pinned $(shasum -a 256 "$W/dl/tiny.bin" | awk '{print $1}') tiny.bin https://example.invalid/tiny.bin" > "$W/here/build-downloads.txt"
  ln "$VT" "$W/dl/ventoy-1.1.19-linux.tar.gz" 2>/dev/null || cp "$VT" "$W/dl/"
  mkfile -n $BYTES "$W/stick.img"; mkfile -n $BYTES "$W/internal.img"; : > "$W/writes"
  info() {   # name location
    printf '   Device Identifier:         disk91\n   Device Node:               /dev/disk91\n   Whole:                     Yes\n'
    printf '   Part of Whole:             disk91\n   Device / Media Name:       %s\n   Protocol:                  %s\n' "$1" "$3"
    printf '   Disk Size:                 16.0 GB (%s Bytes) (exactly %s 512-Byte-Units)\n' $BYTES $SECTORS
    printf '   Device Block Size:         512 Bytes\n   Media Read-Only:           No\n   Device Location:           %s\n' "$2"
    printf '   Removable Media:           Removable\n   Virtual:                   No\n'
  }
  info "Pretend Stick" External USB > "$W/stick.info"
  info "Pretend Stick" Internal "Apple Fabric" > "$W/internal.info"   # same name and size: only "internal" differs
  cat > "$W/bin/diskutil" <<'EOF'
#!/bin/bash
M=$MOCKW
case $1 in info|list) ;; *) echo "mock diskutil $*" >> "$M/diskutil.log"; exit 0;; esac   # never mount/erase for real
if [ "$1" = info ]; then
  case ${2#/dev/} in
    disk91) if [ -f "$M/swapped" ]; then cat "$M/internal.info"; else cat "$M/stick.info"; fi; exit 0;;
    disk91s1) printf '   Device Identifier:         disk91s1\n   Whole:                     No\n   Part of Whole:             disk91\n   Partition Offset:          1048576 Bytes (2048 512-Byte-Device-Blocks)\n   Disk Size:                 16.0 GB (%s Bytes)\n   Mount Point:               %s\n   Volume Name:               Old\n' "$P1BYTES" "$M/mnt"; exit 0;;
    /|/System/Volumes/Data) [ -n "$MOCK_NO_ROOT" ] && { echo "Could not find disk: $2"; exit 1; };;
  esac
fi
if [ "$1 $2" = "list disk91" ]; then printf '/dev/disk91 (external, physical):\n   1: Windows_NTFS Old 16.0 GB disk91s1\n'; exit 0; fi
if [ "$1" = list ] && [ -z "$2" ]; then /usr/sbin/diskutil list; echo "/dev/disk91 (external, physical):"; exit 0; fi
exec /usr/sbin/diskutil "$@"
EOF
  cat > "$W/bin/dd" <<'EOF'
#!/bin/bash
M=$MOCKW; a=(); raw=""
for x in "$@"; do
  case $x in
    of=/dev/rdisk91) if [ -f "$M/swapped" ]; then echo "WRITE-AFTER-SWAP $*" >> "$M/writes"; x="of=$M/internal.img"
                     else echo "WRITE $*" >> "$M/writes"; x="of=$M/stick.img"; fi; raw=1;;
    of=/dev/*) echo "WRITE-OTHER-DEVICE $*" >> "$M/writes"; exit 1;;
    if=/dev/rdisk91) if [ -f "$M/swapped" ]; then x="if=$M/internal.img"; else x="if=$M/stick.img"; fi;;
  esac; a+=("$x")
done
[ -n "$raw" ] && a+=(conv=notrunc)
/bin/dd "${a[@]}"; rc=$?
if [ -n "$raw" ] && [ -n "$SWAP_AFTER_WRITES" ] && [ "$(grep -c '^WRITE ' "$M/writes")" -ge "$SWAP_AFTER_WRITES" ]; then touch "$M/swapped"; fi
exit $rc
EOF
  cat > "$W/bin/newfs_exfat" <<'EOF'
#!/bin/bash
if [ -f "$MOCKW/swapped" ]; then echo "NEWFS-AFTER-SWAP $*" >> "$MOCKW/writes"; else echo "NEWFS $*" >> "$MOCKW/writes"; fi
exit 0
EOF
  cat > "$W/bin/sudo" <<'EOF'
#!/bin/bash
[ "$1" = -v ] && { [ -n "$SWAP_ON_PASSWORD" ] && touch "$MOCKW/swapped"; exit 0; }
exec "$@"
EOF
  cat > "$W/bin/df" <<'EOF'
#!/bin/bash
last=""; for x in "$@"; do last=$x; done
case $last in "$MOCKW/mnt"*) printf 'Filesystem 512-blocks Used Available Capacity Mounted on\n/dev/disk91s1 31199232 0 31199232 0%% %s\n' "$MOCKW/mnt"; exit 0;; esac
exec /bin/df "$@"
EOF
  printf '#!/bin/sh\nexit 0\n' > "$W/bin/freshclam"   # no virus-definition download per pretend build
  chmod +x "$W/bin/"*
}
build() {   # answer args...   -> runs build-mac.sh in the pretend world; output in $OUT, exit code in $RC
  local ans=$1; shift
  OUT=$(cd "$W/here" && printf '%s\n' "$ans" | env MOCKW="$W" P1BYTES=$P1BYTES PATH="$W/bin:$PATH" UNBRICK_DOWNLOADS="$W/dl" TMPDIR="${ADV_TMPDIR:-$W/tmp}" ./build-mac.sh "$@" 2>&1)
  RC=$?
}
nraw() { grep -c '^WRITE ' "$W/writes"; }
bad_writes() { grep -E 'AFTER-SWAP|OTHER-DEVICE' "$W/writes"; }
raw_text() { printf '%s\n' "$OUT" | grep -qiE 'line [0-9]+:|command not found|syntax error|unbound variable|No such file'; }

echo "== build-mac.sh against a pretend stick"
world 0; build "disk91 16" 16 disk91 --boot-only
if [ $RC = 0 ] && [ "$(nraw)" -ge 4 ] && grep -q '^NEWFS' "$W/writes" && [ -z "$(bad_writes)" ]; then ok "control: builds the pretend stick ($(nraw) raw writes, then format)"
else bad "control build failed (rc $RC)"; printf '%s\n' "$OUT" | tail -5 | sed 's/^/          /'; fi
cmp -s <(/bin/dd if="$W/stick.img" bs=512 count=1 2>/dev/null | tail -c 2 | xxd -p) <(echo 55aa) && ok "control: the pretend stick has Ventoy's boot record" || bad "control: no boot record written"

for n in 1 2 3 4; do
  world s$n; SWAP_AFTER_WRITES=$n build "disk91 16" 16 disk91 --boot-only; unset SWAP_AFTER_WRITES
  if [ -z "$(bad_writes)" ] && [ $RC != 0 ]; then ok "stick swapped for an internal drive after raw write $n: nothing more written ($(printf '%s\n' "$OUT" | grep Stopped | head -1))"
  else bad "after raw write $n the swapped-in internal drive was written to: $(bad_writes | wc -l | tr -d ' ') writes/formats (rc $RC)"; fi
done
world p; SWAP_ON_PASSWORD=1 build "disk91 16" 16 disk91 --boot-only
[ -z "$(bad_writes)" ] && [ $RC != 0 ] && [ "$(nraw)" = 0 ] && ok "stick swapped while the password was typed: refused" || bad "swap during password not caught"

world r; MOCK_NO_ROOT=1 build "disk91 16" 16 disk91 --boot-only
[ "$(nraw)" = 0 ] && [ $RC != 0 ] && ok "refuses to erase anything when it can't tell which drive the Mac runs from" || bad "built although the Mac's own drive was unknown (rc $RC)"

world i; : > "$W/mnt/Win11.iso"; WIN_ISO="$W/mnt/Win11.iso" build "disk91 16" 16 disk91 --boot-only
[ "$(nraw)" = 0 ] && [ $RC != 0 ] && ok "refuses when the Windows image to copy lives on the stick being erased" || bad "would erase the Windows image it was asked to copy (rc $RC)"
world t; ADV_TMPDIR="$W/mnt" build "disk91 16" 16 disk91 --boot-only
[ "$(nraw)" = 0 ] && [ $RC != 0 ] && ok "refuses when the scratch folder (TMPDIR) is on the stick" || bad "scratch folder on the stick not refused (rc $RC)"
world d; mkdir -p "$W/mnt/dl"; cp "$W/dl/"* "$W/mnt/dl/"; OUT=$(cd "$W/here" && echo "disk91 16" | env MOCKW="$W" P1BYTES=$P1BYTES PATH="$W/bin:$PATH" UNBRICK_DOWNLOADS="$W/mnt/dl" TMPDIR="$W/tmp" ./build-mac.sh 16 disk91 --boot-only 2>&1); RC=$?
[ "$(nraw)" = 0 ] && [ $RC != 0 ] && ok "refuses when the downloads folder is on the stick" || bad "downloads folder on the stick not refused"

echo "== typed confirmation and drive names"
for a in "disk9 16" "disk91 1" "disk91" "yes" "y" "disk91 16 disk0" "disk0 16" "" "disk91 32"; do
  world c; build "$a" 16 disk91 --boot-only
  [ "$(nraw)" = 0 ] && [ $RC != 0 ] && ok "answer \"$a\" refused, nothing written" || bad "answer \"$a\" accepted"
done
for a in "/dev/disk91 16GB" "DISK91 16" " disk91  16 "; do
  world c; build "$a" 16 disk91 --boot-only
  [ $RC = 0 ] && ok "answer \"$a\" accepted (same drive, written differently)" || bad "answer \"$a\" wrongly refused"
done
world e; OUT=$(cd "$W/here" && env MOCKW="$W" P1BYTES=$P1BYTES PATH="$W/bin:$PATH" UNBRICK_DOWNLOADS="$W/dl" ./build-mac.sh 16 disk91 --boot-only </dev/null 2>&1); RC=$?
[ "$(nraw)" = 0 ] && [ $RC != 0 ] && ok "no answer at all (closed input): nothing written" || bad "closed input went ahead"
ROOTD=$(diskutil info / | sed -n 's/^ *Part of Whole: *//p')
for a in "disk91 $ROOTD" "$ROOTD" "/dev/r$ROOTD" "r$ROOTD" "${ROOTD}s1" "disk0" "disk00" "disk03" "disk91;true" "../disk0" "disk91 disk0" "disk-1" "disk1x"; do
  world n; build "disk91 16" 16 $a --boot-only
  if [ "$(nraw)" = 0 ] && [ $RC != 0 ] && ! raw_text; then ok "drive argument \"$a\" refused in plain words"
  else bad "drive argument \"$a\": rc $RC, $(nraw) writes"; printf '%s\n' "$OUT" | tail -3 | sed 's/^/          /'; fi
done
world n; build "" 16 disk03 --boot-only
printf '%s\n' "$OUT" | grep -q "no drive called disk03" && ok "a name diskutil can't find is reported as 'no drive called', not 'part of a drive'" || bad "disk03 message: $(printf '%s\n' "$OUT" | head -1)"

echo "== nothing reached a real device"
grep -h 'OTHER-DEVICE' "$T"/w*/writes 2>/dev/null | head -3 | sed 's/^/          /'
[ -z "$(grep -h 'OTHER-DEVICE' "$T"/w*/writes 2>/dev/null)" ] && ok "no write was aimed at any /dev/ device but the pretend stick" || bad "a write was aimed at another device"

echo ""
echo "$PASS passed, $FAIL failed"
[ $FAIL = 0 ]
