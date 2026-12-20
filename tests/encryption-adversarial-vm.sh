#!/bin/bash
# Adversarial tests for the encryption gate, on loop devices it makes itself. Run as root on a Linux TEST machine only.
#   sudo bash tests/encryption-adversarial-vm.sh [work dir]
# Each check is something that went wrong (or could have) before; all must PASS.
set -u
SRC="$(cd "$(dirname "$0")/.." && pwd)"
WORK="${1:-/var/tmp/unbrick-enc-adv}"
[ "$(id -u)" = 0 ] || { echo "run as root"; exit 1; }
for t in cryptsetup losetup blkid sfdisk dmsetup python3 setsid script; do command -v $t >/dev/null || { echo "missing $t"; exit 1; }; done

rm -rf "$WORK"; mkdir -p "$WORK/stick/ScanAndFix" "$WORK/out"
cp "$SRC/ScanAndFix/encryption.py" "$WORK/stick/ScanAndFix/"
GATE="$WORK/stick/ScanAndFix/encryption.py"
T=advt$$; IMGD=/var/lib/unbrick-enc-adv; rm -f "$IMGD"/img-*; mkdir -p "$IMGD"; IMG=$IMGD/img-$$   # (old images: from a run cut short)
PASS="adv-pass $$ zebra"; PASSN=0; FAILN=0
ok()   { PASSN=$((PASSN+1)); echo "PASS  $*"; }
bad()  { FAILN=$((FAILN+1)); echo "FAIL  $*"; }
check() { if eval "$1"; then ok "$2"; else bad "$2"; fi; }
cleanup() {
  udevadm settle 2>/dev/null
  umount "$WORK/victim" 2>/dev/null
  vgchange -an "${T}vg" >/dev/null 2>&1
  for m in $(dmsetup ls 2>/dev/null | awk '{print $1}' | grep -E "^(${T}|unbrick-loop)"); do
    case $m in unbrick-loop*) for f in "$IMG".*; do for l in $(losetup -j "$f" 2>/dev/null | cut -d: -f1); do
        case $m in unbrick-$(basename "$l")*) cryptsetup close "$m" 2>/dev/null;; esac; done; done;;
      *) dmsetup remove "$m" 2>/dev/null || cryptsetup close "$m" 2>/dev/null;; esac
  done
  for f in "$IMG".*; do for l in $(losetup -j "$f" 2>/dev/null | cut -d: -f1); do
    for p in "$l"p*; do [ -b "$p" ] && cryptsetup close "unbrick-$(basename "$p")" 2>/dev/null; done
    cryptsetup close "unbrick-$(basename "$l")" 2>/dev/null; losetup -d "$l" 2>/dev/null; done; done
  rm -f "$IMG".*; rmdir "$IMGD" 2>/dev/null; rmdir /run/unbrick/bitlocker-$T 2>/dev/null
}
trap cleanup EXIT
trap 'exit 1' INT TERM
newloop() { truncate -s "${2:-24M}" "$IMG.$1"; losetup -f --show ${3:-} "$IMG.$1"; }
luksfmt() { printf '%s' "${2:-$PASS}" | cryptsetup luksFormat --type luks2 --batch-mode --pbkdf pbkdf2 --pbkdf-force-iterations 1000 --key-file=- "$1"; }
tpmtoken() { printf '{"type":"clevis","keyslots":["0"],"jwe":{"protected":"e30"}}' >"$WORK/out/tok.json"
             cryptsetup token import --json-file "$WORK/out/tok.json" "$1" 2>/dev/null; }
gate() { local key=$1; shift
  if [ -n "$key" ]; then printf '%s\n' "$key" | UNBRICK_STICK="$WORK/stick" setsid -w python3 -I "$GATE" gate "$@" --key-stdin >"$WORK/out/o" 2>>"$WORK/out/err"
  else UNBRICK_STICK="$WORK/stick" setsid -w python3 -I "$GATE" gate "$@" </dev/null >"$WORK/out/o" 2>>"$WORK/out/err"; fi
  RC=$?; LAST=$(tail -n 1 "$WORK/out/o"); cat "$WORK/out/o" >>"$WORK/out/all"; }

echo "== lock: only Unbrick's own unlocks, even with tricky paths"
L=$(newloop victim 48M); luksfmt "$L"
printf '%s' "$PASS" | cryptsetup open --key-file=- "$L" "${T}-victim"; udevadm settle
UNBRICK_STICK="$WORK/stick" python3 -I "$GATE" lock "/dev/mapper/unbrick-x/../${T}-victim" >/dev/null 2>&1
check '[ -e "/dev/mapper/${T}-victim" ]' "lock /dev/mapper/unbrick-x/../<other> leaves the other mapping open"
mkdir -p "$WORK/victim" "/run/unbrick/bitlocker-$T"; mount -t tmpfs -o size=1m none "$WORK/victim"
UNBRICK_STICK="$WORK/stick" python3 -I "$GATE" lock "/run/unbrick/bitlocker-$T/../../..$WORK/victim" >/dev/null 2>&1
check 'mountpoint -q "$WORK/victim"' "lock /run/unbrick/bitlocker-x/../../<mount> leaves that mount alone"
umount "$WORK/victim"

echo "== an open mapping on a TPM-unlocked LUKS disk, and LVM on top of it"
tpmtoken "$L" || echo "  (token import not supported)"
gate "" "/dev/mapper/${T}-victim" firmware --mode auto
check '[ $RC = 10 ] && echo "$LAST" | grep -q TPM' "firmware change on an open TPM LUKS mapping: skip, explains ($LAST)"
if command -v pvcreate >/dev/null && pvcreate -q -y "/dev/mapper/${T}-victim" >/dev/null 2>&1 \
   && vgcreate -q "${T}vg" "/dev/mapper/${T}-victim" >/dev/null 2>&1 && lvcreate -q -y -L 12M -n root "${T}vg" >/dev/null 2>&1; then
  udevadm settle
  gate "" "/dev/mapper/${T}vg-root" boot --mode auto
  check '[ $RC = 10 ] && echo "$LAST" | grep -q TPM' "boot repair on LVM inside a TPM LUKS disk: skip ($LAST)"
  gate "" "/dev/mapper/${T}vg-root" fsck --mode auto
  check '[ $RC = 0 ] && [ "$LAST" = "/dev/mapper/${T}vg-root" ]' "fsck on that unlocked LVM volume: proceed on it"
  vgchange -an "${T}vg" >/dev/null 2>&1
else echo "SKIP  LVM not usable here"; fi
cryptsetup close "${T}-victim"

echo "== a whole disk whose partitions are encrypted"
W=$(newloop whole 48M -P)
printf 'label: gpt\n,16M\n,16M\n' | sfdisk -q "$W" >/dev/null 2>&1; partprobe "$W" 2>/dev/null; udevadm settle
luksfmt "${W}p1" >/dev/null 2>&1 && tpmtoken "${W}p1"
printf '\xeb\x58\x90-FVE-FS-' | dd of="${W}p2" bs=1 conv=notrunc status=none; sync; udevadm settle
gate "" "$W" grub --mode auto
check '[ $RC = 10 ]' "boot repair on a whole disk holding BitLocker/TPM partitions: skip ($LAST)"
gate "" "$W" partition --mode auto
check '[ $RC = 10 ]' "partition change on a whole disk holding locked partitions: skip ($LAST)"
gate "" "$W" ddrescue --mode auto
check '[ $RC = 0 ]' "copying the whole disk: proceed"
cp "$SRC/ScanAndFix/encryption-gate.sh" "$WORK/stick/ScanAndFix/"
RES=$(MODE=auto setsid -w bash -c '. "$1"; _enc_python() { :; }; enc_gate "$2" firmware; echo "rc=$?"' _ "$WORK/stick/ScanAndFix/encryption-gate.sh" "${W}p1" </dev/null 2>>"$WORK/out/err")
check 'echo "$RES" | grep -q "rc=10"' "shim without Python: firmware change on a TPM LUKS partition is skipped"

echo "== the key"
L2=$(newloop ascii); luksfmt "$L2" "pq"
gate "ss" "$L2" fsck --mode auto
check '! grep -a -E "[A-Za-z]\*\*\*|\*\*\*[A-Za-z]" "$WORK/out/err" >/dev/null' "a short wrong key can't be read back from the log by where *** appears"
L3=$(newloop latin); printf 'caf\351 cr\350me' | cryptsetup luksFormat --type luks2 --batch-mode --pbkdf pbkdf2 --pbkdf-force-iterations 1000 --key-file=- "$L3"
printf 'caf\351 cr\350me\n' | UNBRICK_STICK="$WORK/stick" setsid -w python3 -I "$GATE" gate "$L3" fsck --mode auto --key-stdin >"$WORK/out/o" 2>>"$WORK/out/err"; RC=$?
check '[ $RC = 11 ]' "a passphrase that isn't valid UTF-8 still unlocks (rc $RC)"
UNBRICK_STICK="$WORK/stick" python3 -I "$GATE" lock "/dev/mapper/unbrick-$(basename "$L3")" >/dev/null 2>&1
printf 'caf\303\251 \342\202\254\n' | LC_ALL=C PYTHONCOERCECLOCALE=0 PYTHONUTF8=0 UNBRICK_STICK="$WORK/stick" setsid -w python3 -I "$GATE" gate "$L2" fsck --mode auto --key-stdin >"$WORK/out/o" 2>>"$WORK/out/err"; RC=$?
check '[ $RC = 10 ] && grep -q "didn.t unlock" "$WORK/out/o"' "a non-ASCII key under a plain C locale is tried, not silently dropped"
# key on stdin from a terminal: must not be echoed
(sleep 2; printf '%s\n' "$PASS") | UNBRICK_STICK="$WORK/stick" script -qec "python3 -I '$GATE' gate '$L' fsck --mode auto --key-stdin" /dev/null >"$WORK/out/tty" 2>&1
check '! grep -a -F -q "$PASS" "$WORK/out/tty"' "--key-stdin from a terminal: the key isn't echoed on screen"
UNBRICK_STICK="$WORK/stick" python3 -I "$GATE" lock "/dev/mapper/unbrick-$(basename "$L")" >/dev/null 2>&1
# while unlocking, no process anywhere has the passphrase on its command line
L4=$(newloop slow); printf '%s' "$PASS" | cryptsetup luksFormat --type luks2 --batch-mode --pbkdf pbkdf2 --pbkdf-force-iterations 1500000 --key-file=- "$L4"
PF=$(mktemp /run/unbrick-adv-pat.XXXXXX); printf '%s\n' "$PASS" >"$PF"   # the pattern from a file: grep's own command line stays clean
( for i in $(seq 1 80); do for c in /proc/[0-9]*/cmdline; do { tr '\0' ' ' <"$c"; } 2>/dev/null; echo; done | grep -a -F -q -f "$PF" && echo LEAK; sleep 0.05; done ) >"$WORK/out/ps" &
SP=$!; gate "$PASS" "$L4" fsck --mode auto; wait $SP
sh -c 'sleep 2' "$PASS" & sleep 0.5
( for c in /proc/[0-9]*/cmdline; do { tr '\0' ' ' <"$c"; } 2>/dev/null; echo; done | grep -a -F -q -f "$PF" && echo LEAK ) >"$WORK/out/ctl"; wait
check 'grep -q LEAK "$WORK/out/ctl"' "control: the watcher does see a passphrase put on a command line"; rm -f "$PF"
check '[ $RC = 11 ] && ! grep -q LEAK "$WORK/out/ps"' "no command line ever carries the passphrase (rc $RC)"
UNBRICK_STICK="$WORK/stick" python3 -I "$GATE" lock "/dev/mapper/unbrick-$(basename "$L4")" >/dev/null 2>&1

echo "== a very slow (failing) disk"
L5=$(newloop dying 24M); luksfmt "$L5"
dmsetup create "${T}-dying" --table "0 $(blockdev --getsz "$L5") delay $L5 0 25000" && udevadm settle
echo 3 >/proc/sys/vm/drop_caches
S=$(date +%s); gate "" "/dev/mapper/${T}-dying" ddrescue --mode auto; E=$(( $(date +%s) - S ))
check '[ $RC = 0 ] && [ $E -lt 5 ]' "read-only copy of a dying disk: proceeds at once, the disk isn't touched (${E}s)"
S=$(date +%s); gate "" "/dev/mapper/${T}-dying" fsck --mode auto; E=$(( $(date +%s) - S ))
check '[ $E -lt 60 ]' "repair check on a disk that takes 25s per read: gives up in under a minute (${E}s, rc $RC)"
sleep 26; dmsetup remove "${T}-dying" 2>/dev/null

echo "== nothing secret saved, nothing raw shown"
check '! grep -r -a -F -q "$PASS" "$WORK"' "passphrase in no file, log or output"
check '! grep -a -q -E "Traceback|Error:|errno" "$WORK/out/all"' "no tracebacks or raw errors in what the person sees"
echo; echo "$PASSN passed, $FAILN failed"
[ "$FAILN" = 0 ]
