#!/bin/bash
# Adversarial tests for whatbroke.py on real disk images, inside the Lima VM "rstest".
# Developer file: not copied to the stick.      bash tests-whatbroke-adversarial-vm.sh
#  1. tests-whatbroke-adversarial.py with the Kindle fixtures on a FAT32 image, then on Linux's own file system
#     (names that are not valid text, the same name in two Unicode forms);
#  2. the device really read-only (remounted ro) in the middle of a search, and when a search starts;
#  3. the device completely full, when a search starts and in the middle of one;
#  4. the device really unmounted (umount -l) by the program's own hand in the middle of moving files.
# Every scenario ends with undo and a byte-for-byte comparison with the files as they were.
set -e
VM=${VM:-rstest}
SRC="$(cd "$(dirname "$0")" && pwd)"
for i in 1 2 3 4 5 6; do   # the VM is shared: retry if it refuses a new session
  limactl shell "$VM" -- true 2>/dev/null && break; sleep $((i * 5)); done
limactl shell "$VM" -- bash -s "$SRC" <<'VMEOF'
set -e
SRC="$1"; W="$SRC/ScanAndFix/whatbroke.py"; T="$SRC/tests-whatbroke.py"; A="$SRC/tests-whatbroke-adversarial.py"
WORK=$(mktemp -d /var/tmp/wbadv.XXXX);   # not /tmp: a small RAM disk
 IMG="$WORK/kindle.img"; MNT=/mnt/wbadv; STICK="$WORK/stick"; K="$MNT/Kindle"
OPTS="loop,uid=$(id -u),gid=$(id -g),shortname=mixed,utf8"
mountit() { sudo mount -o "$OPTS${1:+,$1}" "$IMG" "$MNT"; }
unmount() { sync; mountpoint -q "$MNT" && sudo umount "$MNT" || true; }
cleanup() { unmount; rm -rf "$WORK"; }
trap cleanup EXIT
newimg() { unmount; rm -f "$IMG"; dd if=/dev/zero of="$IMG" bs=1M count="$1" status=none
           mkfs.vfat -F 32 -n Kindle "$IMG" >/dev/null; mountit; rm -rf "$STICK"; mkdir -p "$STICK"; }
sudo mkdir -p "$MNT"
pass() { echo "   PASS: $*"; }
fail() { echo "   FAIL: $*"; exit 1; }
wbr()  { python3 "$W" "$@" --stick "$STICK" 2>/dev/null; }
notb() { grep -q -e Traceback -e 'File "' <<<"$1" && fail "traceback: $1" || true; }
snap() { (cd "$K" && find . -path ./.unbrick-quarantine -prune -o -type f ! -name .unbrick-id ! -name filler -print0 \
          | sort -z | xargs -0 -r stat -c '%n %s %Y' ; cd "$K" && find . -path ./.unbrick-quarantine -prune -o -type f \
          ! -name .unbrick-id ! -name filler -print0 | sort -z | xargs -0 -r sha256sum); }
phase() { python3 -c "import json,glob,sys; print(json.load(open(glob.glob(sys.argv[1]+'/Prepared/*/bisect.json')[0]))['phase'])" "$STICK" 2>/dev/null || echo none; }
fixture() {   # a Kindle with 200 changes after its fingerprint; prints the culprit
  mkdir -p "$K"
  python3 - "$T" "$K" "$1" >/dev/null <<'PY'
import importlib.util, sys
s = importlib.util.spec_from_file_location("t", sys.argv[1]); t = importlib.util.module_from_spec(s); s.loader.exec_module(t)
t.make_kindle(sys.argv[2], n_books=int(sys.argv[3]))
PY
  wbr baseline "$K" >/dev/null
  python3 - "$T" "$K" <<'PY'
import importlib.util, sys
s = importlib.util.spec_from_file_location("t", sys.argv[1]); t = importlib.util.module_from_spec(s); s.loader.exec_module(t)
print(t.break_kindle(sys.argv[2], 61)[1])
PY
}
answer_to_end() {   # $1 = culprit; answers like a person until the search is done
  local n=0 out
  while [ "$(phase)" != done ]; do
    if [ -e "$K/$1" ]; then a=bad; else a=good; fi
    out=$(wbr bisect "$K" $a); notb "$out"; n=$((n+1)); [ $n -gt 15 ] && fail "too many steps"
  done
  echo $n
}

echo "== FAT32 image, Python $(python3 -c 'import sys;print(sys.version.split()[0])')"
newimg 96
echo; echo "== 1a. Adversarial suite, Kindle fixtures on FAT32"
suite() { local rc=0; "$@" > "$WORK/suite.log" 2>&1 || rc=$?
          grep -E "^(test_|Ran|OK|FAILED)|Error|FAIL" "$WORK/suite.log" | sed -e 's/^/   /' -e 's/ (__main__[^)]*)//'
          [ $rc = 0 ] || fail "suite failed"; }
suite env WHATBROKE_FIXTURES="$MNT" python3 -W ignore "$A"
echo; echo "== 1b. Adversarial suite on Linux's own file system ($(df -T /var/tmp | awk 'NR==2{print $2}'))"
suite env TMPDIR=/var/tmp python3 -W ignore "$A"

echo; echo "== 2. Read-only for real (FAT remounted read-only)"
newimg 96; C=$(fixture 300); before=$(snap)
sudo mount -o remount,ro "$MNT"
out=$(wbr bisect "$K" start || true); notb "$out"
grep -q "Can't write to the device (the drive is read-only" <<<"$out" && [ "$(phase)" = none ] && pass "start on a read-only Kindle is refused, nothing recorded: $(head -c 90 <<<"$out")..." || fail "check on line 72"
sudo mount -o remount,rw "$MNT"
wbr bisect "$K" start >/dev/null
a=$([ -e "$K/$C" ] && echo bad || echo good)
sudo mount -o remount,ro "$MNT"
out=$(wbr bisect "$K" $a || true); notb "$out"
grep -q "Stopped: files can't be moved on the device right now (the drive is read-only" <<<"$out" && pass "made read-only mid-search: stops with a plain line, phase=$(phase)" || fail "made read-only mid-search: stops with a "
sudo mount -o remount,rw "$MNT"
out=$(wbr bisect "$K" $a); grep -q "already counted" <<<"$out" && pass "unlocked, same answer again: '$(grep -m1 already <<<"$out")'" || fail "check on line 80"
n=$(answer_to_end "$C")
[ ! -e "$K/$C" ] && pass "culprit found after $n more answers" || fail "culprit found after $n more answers"
wbr undo "$K" >/dev/null; [ "$(snap)" = "$before" ] && pass "undo: every file back, same bytes, size and date" || fail "files differ after undo"

echo; echo "== 3. Full disk"
newimg 40; C=$(fixture 260); before=$(snap)
dd if=/dev/zero of="$K/filler" bs=64k status=none 2>/dev/null || true; sync
echo "   free space now: $(df -B1 --output=avail "$MNT" | tail -1) bytes"
out=$(wbr bisect "$K" start || true); notb "$out"
grep -q "the drive is full" <<<"$out" && [ "$(phase)" = none ] && pass "start on a full Kindle is refused: $(head -c 80 <<<"$out")..." || fail "check on line 90"
rm "$K/filler"; sync          # (the test's own filler file)
fill() { dd if=/dev/zero of="$K/filler" bs=512 oflag=append conv=notrunc status=none 2>/dev/null || true; sync; }
wbr bisect "$K" start >/dev/null; hit=0
while [ "$(phase)" != done ]; do   # keep the Kindle full while answering, until a step can't fit
  fill; a=$([ -e "$K/$C" ] && echo bad || echo good)
  out=$(wbr bisect "$K" $a || true); notb "$out"
  if grep -q "Stopped: .*the drive is full" <<<"$out"; then
    hit=1; pass "filled up mid-search: '$(head -c 90 <<<"$out")...' phase=$(phase)"
    rm "$K/filler"; sync
    out=$(wbr bisect "$K" $a); grep -q "already counted" <<<"$out" && pass "room made, same answer again finishes the step" || fail "resume"
    break
  fi
done
[ $hit = 1 ] || echo "   (every step fitted in the space left; mid-step full disk not reached)"
rm -f "$K/filler"; sync
n=$(answer_to_end "$C"); [ ! -e "$K/$C" ] && pass "culprit found ($n more answers)" || fail "culprit"
fill
out=$(wbr undo "$K" || true); notb "$out"; echo "   undo on the full Kindle: $(tail -1 <<<"$out" | head -c 110)"
rm -f "$K/filler"; sync
wbr undo "$K" >/dev/null || true
[ "$(snap)" = "$before" ] && pass "undo: every file back, byte-for-byte" || fail "files differ"

echo; echo "== 4. Unplugged for real (umount -l) in the middle of moving files"
newimg 96; C=$(fixture 300); before=$(snap)
out=$(python3 - "$W" "$MNT" "$K" "$STICK" <<'PY'
import importlib.util, sys, subprocess
s = importlib.util.spec_from_file_location("wb", sys.argv[1]); wb = importlib.util.module_from_spec(s); s.loader.exec_module(wb)
r, n = wb.Mover._rename, [0]
def f(self, a, b):
    n[0] += 1
    if n[0] == 40: subprocess.run(["sudo", "umount", "-l", sys.argv[2]], check=True)   # the cable is pulled
    r(self, a, b)
wb.Mover._rename = f
sys.exit(wb.main(["bisect", sys.argv[3], "start", "--stick", sys.argv[4]]))
PY
) || true; notb "$out"
grep -q "disconnected" <<<"$out" && pass "pulled out at the 40th move: '$(grep -m1 disconnected <<<"$out" | head -c 90)...' phase=$(phase)" || fail "check on line 127"
[ -z "$(ls -A "$MNT")" ] && pass "nothing was written where the device used to be" || fail "nothing was written where the device use"
out=$(wbr bisect "$K" bad || true); notb "$out"; echo "   unplugged, answered anyway: $(head -c 100 <<<"$out")"
mountit
out=$(wbr bisect "$K" status); grep -q interrupted <<<"$out" && pass "plugged back in: the step is finished ($(grep -m1 Step <<<"$out" | head -c 60)...)" || fail "check on line 131"
python3 -c "import json,glob,sys; s=json.load(open(glob.glob(sys.argv[1]+'/Prepared/*/bisect.json')[0])); assert not s['dropped'], s['dropped']" "$STICK" && pass "no suspect was silently left out" || fail "no suspect was silently left out"
n=$(answer_to_end "$C"); [ ! -e "$K/$C" ] && pass "culprit found ($n more answers)" || fail "culprit found ($n more answers)"
wbr undo "$K" >/dev/null; [ "$(snap)" = "$before" ] && pass "undo: every file back, byte-for-byte" || fail "files differ"
VMEOF
