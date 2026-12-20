#!/bin/bash
# Real-drive test for diskguard.py on Linux, as root (made for the Lima VM "rstest"):
#   limactl shell rstest -- sudo bash tests-diskguard/vm-test.sh
# Builds a 512 MB drive (loop device) holding a home folder with a large tree of files, then puts device-mapper
# in front of it:  dm-error over a few chosen files (reads fail), dm-delay over one file (each read hangs 15 s),
# (dm-delay: 15 s per read) and a dm-flakey copy that fails every read most of the time. Then checks that:
#   check grades the flakey drive "failing" and gate pauses repairs; the healthy one stays healthy
#   grab opens the broken drive read-only, copies everything readable with matching SHA-256, skips the broken
#     files and the hanging one within the timeout, resumes without copying twice, never writes to the drive
#   image (ddrescue, then the built-in copier) copies every readable byte exactly and maps the bad areas
#   a data drive with no home folders is saved whole (volume mode); nothing prints a Python traceback
set -u
HERE="$(cd "$(dirname "$0")/.." && pwd)"; DG="$HERE/ScanAndFix/diskguard.py"
W=/opt/dg-test; PASS=0; FAIL=0
# The test drives are files on the VM's own disk (vda), so vda counts as "failing" too and nothing may be written
# there; the "stick" and every copy go to the Mac's shared folder, a different drive.
SHARE=${DG_SHARE:-${REPAIRSTICK_HOME:-$HOME/RepairStick}/build/diskguard}; V="$W/vmdisk"; STK="$SHARE/vmstick"; OUT="$SHARE/vmout"
ok() { echo "  PASS $*"; PASS=$((PASS+1)); }
no() { echo "  FAIL $*"; FAIL=$((FAIL+1)); }
# other programs on a shared VM (LVM scans, udisks) open every block device for a moment: keep trying
dmrm() { local i; for i in $(seq 1 60); do dmsetup remove "$1" 2>/dev/null && return 0; dmsetup info "$1" >/dev/null 2>&1 || return 0; sleep 2; done; return 1; }
cleanup() {
  for m in /run/unbrick-grab/* "$W/mnt"; do umount -l "$m" 2>/dev/null; done
  for d in dg-flaky dg-bad dg-base dg-data; do dmrm "$d"; done
  for l in $(losetup -a | grep "$W/vmdisk" | cut -d: -f1); do losetup -d "$l" 2>/dev/null; done
}
trap cleanup EXIT
[ "$(id -u)" = 0 ] || { echo "run as root"; exit 1; }
cleanup; rm -rf "$W" "$STK" "$OUT"; mkdir -p "$W/mnt" "$V" "$STK/Reports" "$OUT"
export UNBRICK_STICK="$STK" MODE=auto
LOG="$W/out.log"; : > "$LOG"
dgrun() { echo "\$ diskguard $*" >>"$LOG"; python3 "$DG" "$@" 2>&1 | tee -a "$LOG"; return ${PIPESTATUS[0]}; }

echo "== building a test drive with a large tree of files"
truncate -s 512M "$V/disk.img"; L=$(losetup -f --show "$V/disk.img")
S=$(blockdev --getsz "$L")
dmsetup create dg-base --table "0 $S linear $L 0"; udevadm settle 2>/dev/null
mkfs.ext4 -q -N 60000 -L testhome /dev/mapper/dg-base
mount /dev/mapper/dg-base "$W/mnt"
python3 - "$W/mnt" <<'EOF'
import os, sys, random, time
r = random.Random(7); root = sys.argv[1]; h = os.path.join(root, "home", "alice")
def put(p, n, age=0):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f: f.write(r.randbytes(n) if hasattr(r, "randbytes") else os.urandom(n))
    t = time.time() - age; os.utime(p, (t, t))
for i in range(20000):                                   # the large tree: 20,000 files, 4 levels deep
    put(os.path.join(h, "Documents", f"y{i % 7}", f"m{i % 13}", f"p{i % 17}", f"note{i}.txt"), 200 + i % 3000, age=i * 60)
for i in range(40): put(os.path.join(h, "Pictures", f"IMG_{i:04d}.jpg"), 900_000 + i * 1000, age=i * 3600)
for i in range(4): put(os.path.join(h, "Videos", f"clip{i}.mp4"), 12_000_000, age=i * 86400)
for i in range(30): put(os.path.join(h, "Downloads", f"file{i}.pdf"), 150_000)
for i in range(10): put(os.path.join(h, "Desktop", f"todo{i}.txt"), 500)
for f, n in (("places.sqlite", 5_000_000), ("logins.json", 2000), ("key4.db", 300_000), ("cookies.sqlite", 100_000)):
    put(os.path.join(h, ".mozilla", "firefox", "ab12.default-release", f), n)
for f in ("Bookmarks", "Login Data", "History"): put(os.path.join(h, ".config", "google-chrome", "Default", f), 40_000)
put(os.path.join(h, ".config", "google-chrome", "Local State"), 3000)
for i in range(50): put(os.path.join(h, ".thunderbird", "x.default", "ImapMail", "imap.example", f"INBOX{i}"), 60_000)
for i in range(200): put(os.path.join(h, ".cache", "junk", f"c{i}"), 10_000)
EOF
sync
# chosen victims: their blocks will fail (dm-error) or hang (dm-delay)
VICTIMS="Videos/clip1.mp4 Pictures/IMG_0005.jpg Documents/y3/m4/p5/note1000.txt Downloads/file7.pdf"
SLOW="Desktop/todo3.txt"
(cd "$W/mnt/home/alice" && find . -type f ! -path './.cache/*' -print0 | xargs -0 sha256sum | sed 's#  \./#  #' | sort -k2) > "$W/orig.sums"
ext() { filefrag -v -b4096 "$W/mnt/home/alice/$1" | awk '/^ *[0-9]+:/{gsub(/\.\./," "); gsub(/:/," "); print $4*8, ($5-$4+1)*8}'; }
: > "$W/bad.ext"; for f in $VICTIMS; do
  if [ "$f" = Videos/clip1.mp4 ]; then ext "$f" | awk '{h=int($2/16)*8; print $1+h, $2-h}' >> "$W/bad.ext"   # only its second half is bad
  else ext "$f" >> "$W/bad.ext"; fi; done
: > "$W/slow.ext"; ext "$SLOW" > "$W/slow.ext"
NFILES=$(wc -l < "$W/orig.sums"); echo "  $NFILES files, $(du -sh "$W/mnt/home" | cut -f1); bad extents: $(wc -l < "$W/bad.ext"), slow: $(wc -l < "$W/slow.ext")"
umount "$W/mnt"
python3 - "$S" "$L" "$W" <<'EOF' > "$W/table"
import sys
size, dev, w = int(sys.argv[1]), sys.argv[2], sys.argv[3]
segs = [(int(a), int(b), "error") for a, b in (l.split() for l in open(w + "/bad.ext"))]
segs += [(int(a), int(b), "delay") for a, b in (l.split() for l in open(w + "/slow.ext"))]
segs.sort(); pos = 0
for a, n, kind in segs:
    if a > pos: print(f"{pos} {a - pos} linear {dev} {pos}")
    print(f"{a} {n} error" if kind == "error" else f"{a} {n} delay {dev} {a} 15000")
    pos = a + n
if pos < size: print(f"{pos} {size - pos} linear {dev} {pos}")
EOF
udevadm settle 2>/dev/null
# swap the healthy mapping for the broken one in place, then rename it (works even while something peeks at it)
{ dmsetup suspend dg-base && dmsetup reload dg-base "$W/table" && dmsetup resume dg-base && dmsetup rename dg-base dg-bad; } \
  || { echo "could not build the broken drive"; exit 1; }
dmsetup create dg-flaky --table "0 $S flakey $L 0 1 5"
BAD=$(basename "$(readlink -f /dev/mapper/dg-bad)"); FLAKY=$(basename "$(readlink -f /dev/mapper/dg-flaky)")
BADSUM=$(sha256sum "$V/disk.img" | cut -d' ' -f1)
echo "  broken drive: $BAD, flakey drive: $FLAKY"

echo "== check"
dgrun check --disk "$FLAKY"; rc=$?
[ $rc = 3 ] && ok "flakey drive graded failing (exit 3)" || no "flakey drive: exit $rc, expected 3"
grep -q "FAILING" "$LOG" && ok "verdict says FAILING in plain words" || no "no FAILING verdict"
dgrun gate "file system repair (fsck)"; rc=$?
[ $rc = 3 ] && ok "gate pauses fsck on the failing drive" || no "gate exit $rc, expected 3"
python3 "$DG" status | python3 -c 'import json,sys; s=json.load(sys.stdin); assert s["pause_heavy"] and s["failing"]' \
  && ok "status JSON says pause_heavy" || no "status JSON"
dgrun check; rc=$?
[ $rc -le 1 ] && ok "this computer's own disk is not failing (exit $rc)" || no "system disk graded failing (exit $rc)"
dgrun gate "DISM"; rc=$?
[ $rc = 0 ] && ok "gate lets repairs go ahead once the drives are fine" || no "gate exit $rc after a healthy check"

echo "== emergency grab from the broken drive (to the stick)"
T0=$(date +%s)
dgrun grab --disk "$BAD" --timeout 5 --countdown 0; rc=$?
T1=$(date +%s)
R="$STK/Rescued/$(hostname -s | sed 's/[^A-Za-z0-9._-]/_/g' | cut -c1-40)"
[ -d "$R" ] && ok "copy made on the stick" || { no "no Rescued folder"; }
[ $rc = 0 ] && ok "grab finished (exit 0) in $((T1-T0)) s" || no "grab exit $rc"
[ $((T1-T0)) -lt 600 ] && ok "the hanging file didn't hold things up" || no "took $((T1-T0)) s"
COPIED=$(wc -l < "$R/SHA256SUMS")
(cd "$R" && sha256sum --quiet -c SHA256SUMS) && ok "all $COPIED copies match their SHA-256" || no "checksum mismatch in the copy"
python3 - "$R" "$W/orig.sums" "$VICTIMS" "$SLOW" <<'EOF'
import json, sys, os
R, orig, victims, slow = sys.argv[1], sys.argv[2], sys.argv[3].split(), sys.argv[4]
want = {}
for l in open(orig):
    h, p = l.rstrip("\n").split("  ", 1); want[p] = h
man = [json.loads(l) for l in open(os.path.join(R, "manifest.jsonl"))]
got = {}
for m in man:
    rel = m["src"].split("/home/alice/", 1)[-1]; got[rel] = m
bad = 0
for p, h in want.items():
    m = got.get(p)
    if p in victims:
        if not m or m["status"] != "skipped" or m["why"] != "unreadable": print("  FAIL victim not skipped as unreadable:", p, m and m.get("why")); bad += 1
    elif p == slow:
        if not m or m["status"] != "skipped" or m["why"] != "stalled": print("  FAIL hanging file not skipped as stalled:", p, m and m.get("why")); bad += 1
    elif os.path.basename(os.path.dirname(p)) == "ab12.default-release" and p.endswith("cookies.sqlite"):
        if m: print("  FAIL cookies were copied"); bad += 1
    elif p.startswith(".config/google-chrome/Default/History"):
        if m: print("  FAIL history was copied"); bad += 1
    else:
        if not m or m["status"] != "ok" or m["sha256"] != h: print("  FAIL not copied right:", p, m and m.get("status")); bad += 1
print(f"  {'PASS' if not bad else 'FAIL'} manifest: {sum(1 for m in man if m['status']=='ok')} ok, "
      f"{sum(1 for m in man if m['status']=='skipped')} skipped, {bad} wrong")
partial = [m for m in man if m.get("partial")]
print(f"  {'PASS' if any('clip1' in m['src'] for m in partial) else 'FAIL'} the readable start of the broken video was kept as .partial")
order = [m["src"] for m in man if m["status"] == "ok"]
first = [i for i, s in enumerate(order) if "/.mozilla/" in s or "/google-chrome/" in s]
print(f"  {'PASS' if first and max(first) < 10 else 'FAIL'} bookmarks and password files were saved first")
vid = [i for i, s in enumerate(order) if "/Videos/" in s]; txt = [i for i, s in enumerate(order) if "/Desktop/" in s]
print(f"  {'PASS' if vid and txt and min(vid) > max(txt) else 'FAIL'} small files before big videos")
sys.exit(1 if bad else 0)
EOF
[ $? = 0 ] && PASS=$((PASS+1)) || FAIL=$((FAIL+1))
grep -q "^.*couldn't read it" "$LOG" && ok "skipped files explained in words" || no "no plain explanation for skipped files"
[ -d "$R/alice/.cache" ] && no "cache folder copied" || ok "cache folders left out"
sleep 2
grep -q " /run/unbrick-grab" /proc/mounts && no "the broken drive was left open" || ok "the broken drive was closed again"

echo "== grab again: continues, copies nothing twice, doesn't touch the bad files again"
T0=$(date +%s); dgrun grab --disk "$BAD" --timeout 5 --countdown 0 >/dev/null; T1=$(date +%s)
[ -z "$(cut -d' ' -f3- "$R/SHA256SUMS" | sort | uniq -d)" ] && [ "$(wc -l < "$R/SHA256SUMS")" -le $((COPIED + 2)) ] \
  && ok "second run copied nothing twice" || no "second run copied files again"
[ $((T1-T0)) -lt 120 ] && ok "second run quick ($((T1-T0)) s): the hanging file wasn't retried" || no "second run took $((T1-T0)) s"
[ "$(sha256sum "$V/disk.img" | cut -d' ' -f1)" = "$BADSUM" ] && ok "the broken drive's contents are unchanged (nothing written)" || no "the drive was written to"

echo "== image of the broken drive"
for how in ddrescue builtin; do
  rm -rf "$OUT/img"; mkdir -p "$OUT/img"
  EXTRA=""; [ $how = builtin ] && EXTRA=--builtin
  command -v ddrescue >/dev/null || [ $how = builtin ] || { echo "  (ddrescue not installed: skipping that one)"; continue; }
  T0=$(date +%s)
  dgrun image "$BAD" --to "$OUT/img" --timeout 5 $EXTRA; rc=$?
  T1=$(date +%s)
  IMG=$(ls "$OUT"/img/Rescued/*/*.img 2>/dev/null | head -1); MAP="${IMG%.img}.map"
  [ $rc = 0 ] && [ -f "$IMG" ] && ok "$how image made in $((T1-T0)) s" || { no "$how image: exit $rc"; continue; }
  python3 - "$IMG" "$MAP" "$V/disk.img" "$W/bad.ext" "$W/slow.ext" "$how" <<'EOF'
import sys
img, mp, truth, badf, slowf, how = sys.argv[1:]
blocks = []
for l in open(mp):
    l = l.split("#")[0].split()
    if len(l) == 3 and l[2] in "+-*/?": blocks.append((int(l[0], 0), int(l[1], 0), l[2]))
blocks = blocks[1:] if blocks and len(blocks[0]) == 3 and blocks[0][2] not in "+-*/?" else blocks
bad = [(int(a) * 512, int(b) * 512) for a, b in (l.split() for l in open(badf))]
slow = [(int(a) * 512, int(b) * 512) for a, b in (l.split() for l in open(slowf))]
A, B = open(img, "rb"), open(truth, "rb")
wrong = 0; good = 0
for pos, n, s in blocks:
    if s != "+": continue
    A.seek(pos); B.seek(pos); off = 0
    while off < n:
        k = min(1 << 20, n - off)
        if A.read(k) != B.read(k): wrong += 1
        off += k
    good += n
    for a, ln in bad:
        if a < pos + n and pos < a + ln: wrong += 1; print("  a bad area was marked as copied", a)
unread = sum(n for p, n, s in blocks if s != "+"); badsz = sum(n for a, n in bad)
print(f"  {'PASS' if not wrong else 'FAIL'} {how}: every byte marked copied matches the drive ({good >> 20} MB), "
      f"and every bad area is marked unreadable ({unread >> 10} KB unreadable, {badsz >> 10} KB really bad)")
print(f"  {'PASS' if unread < 64 << 20 else 'FAIL'} {how}: the unreadable part stays small (bad areas jumped over, then gone back for)")
sys.exit(1 if wrong or unread >= 64 << 20 else 0)
EOF
  [ $? = 0 ] && PASS=$((PASS+1)) || FAIL=$((FAIL+1))
done

echo "== a data drive with no home folders is saved whole"
truncate -s 64M "$V/data.img"; L2=$(losetup -f --show "$V/data.img")
mkfs.ext4 -q -L photos "$L2"; mount "$L2" "$W/mnt"
mkdir -p "$W/mnt/Holiday 2025" "$W/mnt/Windows"; for i in 1 2 3; do head -c 100000 /dev/urandom > "$W/mnt/Holiday 2025/p$i.jpg"; done
head -c 1000 /dev/urandom > "$W/mnt/Windows/notmine.dll"; umount "$W/mnt"
dmsetup create dg-data --table "0 $(blockdev --getsz "$L2") linear $L2 0"
DATA=$(basename "$(readlink -f /dev/mapper/dg-data)")
dgrun grab --disk "$DATA" --countdown 0 --to "$OUT/datacopy" >/dev/null; rc=$?
n=$(find "$OUT/datacopy" -name 'p*.jpg' | wc -l)
[ $rc = 0 ] && [ "$n" = 3 ] && ok "data drive: its photos were saved" || no "data drive: exit $rc, $n photos"
find "$OUT/datacopy" -name notmine.dll | grep -q . && no "system folder copied from the data drive" || ok "data drive: system folders left out"

echo "== destination on the failing drive is refused; no tracebacks anywhere"
mount -o ro "$L2" "$W/mnt" 2>/dev/null
dgrun grab --disk "$DATA" --countdown 0 --to "$W/mnt/x" >/dev/null; rc=$?
umount "$W/mnt" 2>/dev/null
[ $rc != 0 ] && ok "refused to write the copy onto the failing drive" || no "wrote onto the failing drive"
grep -q "Traceback" "$LOG" && no "a traceback was printed" || ok "no tracebacks in any output"
grep -qiE "errno|Exception|OSError" "$LOG" && no "raw error text leaked" || ok "no raw error text in any output"

echo; echo "RESULT: $PASS passed, $FAIL failed (log: $LOG)"
[ $FAIL = 0 ]
