#!/bin/bash
# Test whatbroke.py on a real FAT32 disk image laid out like a Kindle's USB storage, inside the Lima VM "rstest".
# Developer file: not copied to the stick.   bash tests-whatbroke-vm.sh
#  1. the whole test suite with the Kindle fixtures on the FAT image, unmounting and remounting it between
#     bisect steps (= unplugging and plugging the Kindle back in);
#  2. an end-to-end run through the command line where the program is KILLED (kill -9) in the middle of
#     moving files, then carried on, then undone.
set -e
VM=${VM:-rstest}
SRC="$(cd "$(dirname "$0")" && pwd)"
limactl shell "$VM" -- bash -s "$SRC" <<'VMEOF'
set -e
SRC="$1"; W="$SRC/ScanAndFix/whatbroke.py"; T="$SRC/tests-whatbroke.py"
IMG=/var/tmp/wb-kindle.img; MNT=/mnt/wbkindle; WORK=$(mktemp -d /var/tmp/wbtest.XXXX)   # not /tmp: a small RAM disk
OPTS="loop,uid=$(id -u),gid=$(id -g),shortname=mixed,utf8"
mountit()  { sudo mount -o "$OPTS" "$IMG" "$MNT"; }
replug()   { sync; sudo umount "$MNT"; mountit; }
cleanup()  { mountpoint -q "$MNT" && sudo umount "$MNT"; rm -rf "$WORK" "$IMG"; }
trap cleanup EXIT
mountpoint -q "$MNT" && sudo umount "$MNT"
sudo mkdir -p "$MNT"; rm -f "$IMG"
dd if=/dev/zero of="$IMG" bs=1M count=96 status=none
mkfs.vfat -F 32 -n Kindle "$IMG" >/dev/null
mountit
echo "== FAT32 image mounted at $MNT ($(findmnt -no FSTYPE "$MNT")), Python $(python3 -c 'import sys;print(sys.version.split()[0])')"

echo; echo "== 1. Test suite, Kindle fixtures on FAT, replugged between every bisect step"
WHATBROKE_FIXTURES="$MNT" REPLUG_CMD="sync; sudo umount $MNT && sudo mount -o $OPTS $IMG $MNT" \
  python3 -W ignore "$T" > "$WORK/suite.log" 2>&1 && rc=0 || rc=$?
tail -n 18 "$WORK/suite.log"; [ $rc = 0 ] || { echo "FAIL: the test suite failed"; exit 1; }

echo; echo "== 2. Command line, killed mid-step, carried on, undone"
STICK="$WORK/stick"; K="$MNT"
find "$K" -mindepth 1 -delete 2>/dev/null || true
python3 - "$T" "$K" <<'PY'
import importlib.util, sys
s = importlib.util.spec_from_file_location("t", sys.argv[1]); t = importlib.util.module_from_spec(s); s.loader.exec_module(t)
t.make_kindle(sys.argv[2], n_books=400)
PY
python3 "$W" baseline "$K" --stick "$STICK" 2>/dev/null
CULPRIT=$(python3 - "$T" "$K" <<'PY'
import importlib.util, sys
s = importlib.util.spec_from_file_location("t", sys.argv[1]); t = importlib.util.module_from_spec(s); s.loader.exec_module(t)
print(t.break_kindle(sys.argv[2], 133, mtime=t.FUTURE)[1])   # wrong clock too: everything dated 2040
PY
)
echo "   the file that breaks it (hidden from the tool): $CULPRIT"
replug
snap() { (cd "$K" && find . -path ./.unbrick-quarantine -prune -o -type f ! -name .unbrick-id -print0 | sort -z | xargs -0 sha256sum); }
snap > "$WORK/before"
python3 "$W" suspects "$K" --stick "$STICK" 2>/dev/null | sed -n '1,6p'
# kill -9 while it is moving the first 100 files
python3 "$W" bisect "$K" start --stick "$STICK" >/dev/null 2>&1 & P=$!
for i in $(seq 1 4000); do   # wait until it has started moving files, then pull the plug
  L=$(cat "$K"/.unbrick-quarantine/*/restore-log.jsonl 2>/dev/null | wc -l); [ "$L" -ge 10 ] && break; sleep 0.002; done
kill -9 $P 2>/dev/null && echo "   killed the program (kill -9) after $L log lines of the 200 that step 1 writes" || echo "   (step 1 finished before the kill)"
wait $P 2>/dev/null || true
replug
STATE=$(ls "$STICK"/Prepared/*/bisect.json)
python3 -c "import json,sys; print('   state after the kill:', json.load(open(sys.argv[1]))['phase'])" "$STATE"
N_ORIG=$(find "$K" -path "$K/.unbrick-quarantine" -prune -o -type f -print | wc -l)
python3 "$W" bisect "$K" status --stick "$STICK" 2>/dev/null | head -3
steps=0
while [ "$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['phase'])" "$STATE" 2>/dev/null || echo done)" != done ]; do
  replug
  if [ -e "$K/$CULPRIT" ]; then A=bad; else A=good; fi
  steps=$((steps+1))
  OUT=$(python3 "$W" bisect "$K" $A --stick "$STICK" 2>/dev/null)
  echo "$OUT" | grep -q Traceback && { echo "TRACEBACK"; exit 1; }
  echo "   answer $steps: $A -> $(echo "$OUT" | grep -m1 -E '^Step|^Found|^After' )"
  [ $steps -gt 12 ] && { echo "FAIL: too many steps"; exit 1; }
done
FOUND=$(python3 -c "import json,sys,glob; print(json.load(open(glob.glob(sys.argv[1]+'/Prepared/*/bisect.json')[0]))['culprit'])" "$STICK")
[ "$FOUND" = "$CULPRIT" ] && echo "   PASS: found the culprit in $steps answers (log2(200) = 7.6)" || { echo "FAIL: found $FOUND"; exit 1; }
[ ! -e "$K/$CULPRIT" ] && [ -n "$(find "$K/.unbrick-quarantine" -path "*$CULPRIT")" ] && echo "   PASS: culprit is in quarantine on the device, everything else back"
replug
python3 "$W" undo "$K" --stick "$STICK"
snap > "$WORK/after"
cmp -s "$WORK/before" "$WORK/after" && echo "   PASS: after undo every file is back with identical contents ($(wc -l < "$WORK/after") files)" || { echo "FAIL: files differ"; diff "$WORK/before" "$WORK/after" | head; exit 1; }
echo "   restore log on the device: $(cat "$K"/.unbrick-quarantine/*/restore-log.jsonl | wc -l) lines; on the stick: $(wc -l < "$STICK"/Prepared/*/restore-log.jsonl) lines"
grep -rIl --include='*.json*' -e "$HOME" -e "$(hostname)" "$STICK" "$K/.unbrick-quarantine" 2>/dev/null && { echo "FAIL: personal data in logs"; exit 1; } || echo "   PASS: no home folder or computer name in the stick's files or logs"
VMEOF
