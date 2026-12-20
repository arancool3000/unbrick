#!/bin/bash
# Real LUKS test for the encryption gate, on loop devices. Run as root on a Linux test machine (never on a computer
# whose disks matter: it only touches loop devices it makes itself, and removes them afterwards).
#   sudo bash tests/encryption-vm.sh [work dir]
# e.g. limactl shell rstest -- sudo bash /path/to/stick/tests/encryption-vm.sh /Users/<you>/RepairStick/build/encryption-test
set -u
SRC="$(cd "$(dirname "$0")/.." && pwd)"
WORK="${1:-/var/tmp/unbrick-encryption-test}"
[ "$(id -u)" = 0 ] || { echo "run as root"; exit 1; }
for t in cryptsetup losetup blkid mkfs.ext4 e2fsck python3 setsid wipefs; do command -v $t >/dev/null || { echo "missing $t"; exit 1; }; done

rm -rf "$WORK"; mkdir -p "$WORK/stick/ScanAndFix" "$WORK/out"
cp "$SRC/ScanAndFix/encryption.py" "$SRC/ScanAndFix/encryption-gate.sh" "$WORK/stick/ScanAndFix/"
GATE="$WORK/stick/ScanAndFix/encryption.py"; BK="$WORK/stick/Backups/encryption"
mkdir -p /var/lib/unbrick-enc-test   # images on disk: the test VM is short of memory
IMG=/var/lib/unbrick-enc-test/img-$$; PASS="Tr0ub4dor & 3 horses $$"; WRONG="not the passphrase"
PASSN=0; FAILN=0
ok()   { PASSN=$((PASSN+1)); echo "PASS  $*"; }
bad()  { FAILN=$((FAILN+1)); echo "FAIL  $*"; }
check() { if eval "$1"; then ok "$2"; else bad "$2"; fi; }
cleanup() {
  udevadm settle 2>/dev/null; cryptsetup close enc-test-setup 2>/dev/null; cryptsetup close enc-test-open 2>/dev/null
  for f in "$IMG".*; do for l in $(losetup -j "$f" 2>/dev/null | cut -d: -f1); do
    cryptsetup close "unbrick-$(basename "$l")" 2>/dev/null; losetup -d "$l" 2>/dev/null; done; done
  rm -f "$IMG".*; rmdir /var/lib/unbrick-enc-test 2>/dev/null
}
trap cleanup EXIT
trap 'exit 1' INT TERM
newloop() { truncate -s "${2:-32M}" "$IMG.$1"; losetup -f --show "$IMG.$1"; }   # cleanup finds them by file
# the gate, with no screen to ask on (setsid: no terminal), key (if any) on stdin
gate() { local key=$1; shift
  if [ -n "$key" ]; then printf '%s\n' "$key" | UNBRICK_STICK="$WORK/stick" setsid -w python3 -I "$GATE" gate "$@" --key-stdin >"$WORK/out/o" 2>>"$WORK/out/err"
  else UNBRICK_STICK="$WORK/stick" setsid -w python3 -I "$GATE" gate "$@" </dev/null >"$WORK/out/o" 2>>"$WORK/out/err"; fi
  RC=$?; OUT=$(cat "$WORK/out/o"); LAST=$(tail -n 1 "$WORK/out/o"); cat "$WORK/out/o" >>"$WORK/out/all"; }

echo "== LUKS on a loop device"
L=$(newloop luks)
printf '%s' "$PASS" | cryptsetup luksFormat --type luks2 --batch-mode --pbkdf pbkdf2 --pbkdf-force-iterations 1000 --key-file=- "$L" || { echo "luksFormat failed"; exit 1; }
printf '%s' "$PASS" | cryptsetup open --key-file=- "$L" enc-test-setup && mkfs.ext4 -q /dev/mapper/enc-test-setup && cryptsetup close enc-test-setup
UUID=$(blkid -p -o value -s UUID "$L")

gate "" "$L" fsck --mode auto
check '[ $RC = 10 ] && echo "$LAST" | grep -q "locked"' "locked + no key: skip ($LAST)"
check 'ls "$BK"/luks-header-"$UUID"-*.img >/dev/null 2>&1' "header copied to the stick before anything else"
HB=$(ls "$BK"/luks-header-"$UUID"-*.img 2>/dev/null | head -1)
check '[ "$(stat -c %a "$HB")" = 600 ]' "header copy is private (600)"
check 'cryptsetup isLuks "$HB" && [ "$(cryptsetup luksUUID "$HB")" = "$UUID" ]' "header copy is a valid LUKS header of the same disk"

gate "$WRONG" "$L" fsck --mode auto
check '[ $RC = 10 ] && echo "$LAST" | grep -q "didn.t unlock"' "wrong passphrase: skip, says so"
check '[ ! -e /dev/mapper/unbrick-$(basename $L) ]' "wrong passphrase: nothing opened"

gate "$PASS" "$L" fsck --mode auto
MAP=$LAST
check '[ $RC = 11 ] && [ -b "$MAP" ]' "right passphrase: unlocked as $MAP"
check 'e2fsck -n "$MAP" >/dev/null 2>&1' "the unlocked file system can be checked (e2fsck -n clean)"
check 'grep -q "cryptsetup close" "$BK/undo-log.txt"' "undo log says how to lock it again"

gate "" "$L" fsck --mode auto
check '[ $RC = 0 ] && [ "$LAST" = "$MAP" ]' "already unlocked: proceed on the mapping"
gate "" "$MAP" fsck --mode auto
check '[ $RC = 0 ] && [ "$LAST" = "$MAP" ]' "mapping given directly: proceed"
check '[ "$(ls "$BK"/luks-header-"$UUID"-*.img | wc -l)" = 1 ]' "one header copy per disk per day, not one per call"

UNBRICK_STICK="$WORK/stick" python3 -I "$GATE" lock "$MAP" >/dev/null
check '[ ! -e "$MAP" ]' "lock closes what the gate opened"
UNBRICK_STICK="$WORK/stick" python3 -I "$GATE" lock /dev/mapper/something-else >/dev/null; RC=$?
check '[ $RC = 1 ]' "lock refuses mappings Unbrick didn't make"

if command -v script >/dev/null; then   # a person at the screen: help text, hidden typing, then unlocked
  (sleep 3; printf '%s\n' "$PASS") | UNBRICK_STICK="$WORK/stick" script -qec "python3 -I '$GATE' gate '$L' fsck --mode ask" /dev/null >"$WORK/out/tty" 2>/dev/null; RC=$?
  check '[ $RC = 11 ] && grep -q "passphrase you type when this computer starts" "$WORK/out/tty"' "on screen: calm help, key field, unlocked"
  check '! grep -a -F -q "$PASS" "$WORK/out/tty"' "on screen: the typed passphrase is not shown"
  UNBRICK_STICK="$WORK/stick" python3 -I "$GATE" lock "/dev/mapper/unbrick-$(basename "$L")" >/dev/null
fi
gate "" "$L" fsck --mode scan
check '[ $RC = 10 ]' "scan mode: locked disk is reported, nothing unlocked"
gate "" "$L" resize --mode auto
check '[ $RC = 10 ] && echo "$LAST" | grep -q "Unlock it first"' "partition change on a locked disk: skip"
gate "" "$L" fwupd --mode auto
check '[ $RC = 0 ]' "firmware update with a passphrase-only LUKS disk: proceed"
gate "" "$L" ddrescue --mode auto
check '[ $RC = 0 ] && [ "$LAST" = "$L" ]' "copying a locked disk: proceed (no unlock needed)"

echo "== header restore really works"
L2=$(newloop copy); dd if="$IMG.luks" of="$L2" bs=1M status=none conv=notrunc
wipefs -a -q "$L2"
check '! cryptsetup isLuks "$L2"' "copy with its header wiped is no longer LUKS"
cryptsetup luksHeaderRestore --batch-mode "$L2" --header-backup-file "$HB" >/dev/null 2>&1
check 'printf "%s" "$PASS" | cryptsetup open --test-passphrase --key-file=- "$L2"' "restored from the stick's copy: opens with the passphrase again"

echo "== TPM-unlocked LUKS before a firmware change"
L3=$(newloop tpm 20M)
printf '%s' "$PASS" | cryptsetup luksFormat --type luks2 --batch-mode --pbkdf pbkdf2 --pbkdf-force-iterations 1000 --key-file=- "$L3"
printf '{"type":"clevis","keyslots":["0"],"jwe":{"protected":"e30"}}' >"$WORK/out/tok.json"
if cryptsetup token import --json-file "$WORK/out/tok.json" "$L3" 2>/dev/null; then
  gate "" "$L3" firmware --mode auto
  check '[ $RC = 10 ] && echo "$LAST" | grep -q "TPM"' "TPM token + firmware in auto mode: skip, explains"
else echo "SKIP  token import not supported here"; fi

echo "== BitLocker signature (from a Linux rescue system)"
L4=$(newloop bl 1M)
printf '\xeb\x58\x90-FVE-FS-' | dd of="$L4" bs=1 conv=notrunc status=none; sync
gate "" "$L4" ntfsfix --mode auto
check '[ $RC = 10 ] && echo "$LAST" | grep -q "BitLocker"' "BitLocker disk, no key: skip ($LAST)"
gate "" "$L4" bootrec --mode auto
check '[ $RC = 10 ] && echo "$LAST" | grep -q "recovery key"' "boot repair from outside Windows in auto mode: skip"
gate "123456" "$L4" ntfsfix --mode auto
check '[ $RC = 10 ] && echo "$LAST" | grep -q "48 digits"' "mistyped recovery key: caught before trying"

echo "== VeraCrypt heuristic"
L5=$(newloop vc 2M); dd if=/dev/urandom of="$L5" bs=1M count=2 status=none
gate "" "$L5" fsck --mode auto
check '[ $RC = 10 ] && echo "$LAST" | grep -q "VeraCrypt"' "random-looking partition: left untouched"
L6=$(newloop blank 2M)
gate "" "$L6" fsck --mode auto
check '[ $RC = 0 ]' "blank partition: not mistaken for VeraCrypt"

echo "== bash shim (with and without Python)"
OUT=$(UNBRICK_STICK="$WORK/stick" MODE=auto setsid -w bash "$WORK/stick/ScanAndFix/encryption-gate.sh" "$L" fs </dev/null 2>>"$WORK/out/err"); RC=$?
check '[ $RC = 10 ]' "shim with Python: locked LUKS skipped"
RES=$(MODE=auto setsid -w bash -c '. "$1"; _enc_python() { :; }; enc_gate "$2" fs; echo "rc=$? reason=$ENC_REASON"' _ "$WORK/stick/ScanAndFix/encryption-gate.sh" "$L" </dev/null 2>>"$WORK/out/err")
check 'echo "$RES" | grep -q "rc=10 reason=.*locked"' "shim without Python: locked LUKS skipped"
printf '%s' "$PASS" | cryptsetup open --key-file=- "$L" enc-test-open || echo "  (setup: open failed; open now: $(dmsetup ls | tr '\n' ' '))"; udevadm settle 2>/dev/null
RES=$(MODE=auto setsid -w bash -c '. "$1"; _enc_python() { :; }; enc_gate "$2" fs; echo "rc=$? dev=$ENC_DEV"' _ "$WORK/stick/ScanAndFix/encryption-gate.sh" "$L" </dev/null 2>>"$WORK/out/err")
check 'echo "$RES" | grep -q "rc=0 dev=/dev/mapper/enc-test-open"' "shim without Python: unlocked LUKS repairs the mapping ($RES)"
cryptsetup close enc-test-open

echo "== nothing secret saved, nothing raw on screen"
check '! grep -r -a -F -q "$PASS" "$WORK"' "passphrase is in no file, report, log or output under the work folder"
check '! grep -q -E "Traceback|Error:|errno" "$WORK/out/all"' "no tracebacks or raw errors in what the person sees"

echo; echo "$PASSN passed, $FAILN failed"
[ "$FAILN" = 0 ]
