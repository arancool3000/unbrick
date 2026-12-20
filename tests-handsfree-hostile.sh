#!/bin/bash
# Hostile and missing-tool tests for the hands-free repair (ScanAndFix/offline-repair.sh, ventoy/autorun).
# Run on the Mac:  bash tests-handsfree-hostile.sh      (everything happens inside the Lima test VM "rstest")
# Each case builds small disk images on loop devices inside the VM and checks that:
#   - check-only and "failing disk" runs change no disk image at all (journals are not replayed either)
#   - an unknown MODE falls back to check only
#   - a hibernated Windows is never written to, even when the hibernation probe tool is missing
#   - odd or hostile file names and system names never put raw errors or terminal codes on the screen
#   - a missing tool is reported plainly, never as disk damage
#   - a hostile loop-guard file can't run commands; autorun with no stick says so in one plain line
VM=${VM:-rstest}
SRC="$(cd "$(dirname "$0")" && pwd)"
limactl shell "$VM" -- sudo env SRC="$SRC" SHOW="${SHOW:-}" unshare --mount --propagation private bash -s <<'VMEOF'
set -u
B=/root/hfhostile; PASS=0; FAIL=0
ok()  { echo "  PASS: $*"; PASS=$((PASS+1)); }
bad() { echo "  FAIL: $*"; FAIL=$((FAIL+1)); }
chk() { if eval "$2"; then ok "$1"; else bad "$1"; fi; }
LOOPS=""
cleanup() {
  for m in $(findmnt -rn -o TARGET | grep "^$B/" | sort -r); do umount "$m" 2>/dev/null || umount -l "$m"; done
  for l in $LOOPS; do losetup -d "$l" 2>/dev/null; done
}
trap cleanup EXIT
cleanup; rm -rf "$B" /tmp/hf-decoy; mkdir -p "$B"; cd "$B"
RAW='traceback|command not found|No such file|Permission denied|: line [0-9]+|^bash:|^mount:|^umount:|ntfs-3g:|e2fsck:|Read-only file system|No space left'
noraw() { ! grep -q -i -E "$RAW" "$1" && ! grep -q "$(printf '\033')" "$1"; }
# break a tool (it is there but can't run), or remove it (its folder is swapped for links to everything else);
# both only inside this test's private set of mounts
breaktool() { mount --bind /dev/null "$(command -v "$1")"; }
unbreak()   { umount "$(command -v "$1")"; }
hide() {
  local p d f; p=$(readlink -f "$(command -v "$1")"); d=$(dirname "$p")
  mkdir -p "$B/real$d" "$B/ovl$d"; mount --bind "$d" "$B/real$d"; rm -rf "$B/ovl$d"; mkdir -p "$B/ovl$d"
  for f in "$B/real$d"/*; do [ "${f##*/}" = "$1" ] || ln -s "$f" "$B/ovl$d/${f##*/}"; done
  mount --bind "$B/ovl$d" "$d"; HIDDEN="$d $HIDDEN"
}
unhide() { local d; for d in $HIDDEN; do umount "$d"; umount "$B/real$d"; done; HIDDEN=""; }
HIDDEN=""
EICAR='X5O!P%@AP[4\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*'

mkdir -p stick/Tools/clamav-db stick/Reports stick/Quarantine
(cd "$SRC" && tar --exclude=.git -cf - ScanAndFix ventoy) | tar -C stick -xf -
printf '%s' "$EICAR" > e.txt
echo "$(md5sum e.txt | cut -d' ' -f1):$(wc -c < e.txt):Unbrick.Test.EICAR" > stick/Tools/clamav-db/test.hdb
mkdir -p stub; for c in reboot poweroff systemctl efibootmgr; do printf '#!/bin/sh\necho "STUB %s $*" >> %s/stub.log\n' "$c" "$B" > stub/$c; chmod +x stub/$c; done
mkdir -p failing; cp stub/* failing/
printf '#!/bin/sh\necho "SMART overall-health self-assessment test result: FAILED!"\n' > failing/smartctl; chmod +x failing/smartctl
run() { PATH="$B/stub:$PATH" NOREBOOT=1 STICK="$B/stick" bash stick/ScanAndFix/offline-repair.sh </dev/null; }

# a small Linux root whose journal still needs replaying, with a hostile name and hostname
truncate -s 64M lin.img; mkfs.ext4 -q -F lin.img; LL=$(losetup -f --show lin.img); LOOPS="$LOOPS $LL"
mkdir -p r; mount "$LL" r; mkdir -p r/etc r/boot r/usr/bin
printf 'PRETTY_NAME="Evil\033[2J\033]0;owned\007 Linux"\n' > r/etc/os-release
printf '..\033[31m\n' > r/etc/hostname
printf 'UUID=* /usr ext4 defaults 0 0\n' > r/etc/fstab
umount r; debugfs -w -R "feature needs_recovery" "$LL" >/dev/null 2>&1
# a hibernated Windows (hiberfil.sys says HIBR) with a test virus in a user folder
truncate -s 64M hib.img; HL=$(losetup -f --show hib.img); LOOPS="$LOOPS $HL"
mkfs.ntfs -q -f -L Win "$HL" 2>/dev/null; mkdir -p w; ntfs-3g "$HL" w
mkdir -p w/Windows/System32 w/Users/Ann; printf '%s' "$EICAR" > w/Users/Ann/virus.exe
{ printf 'HIBR'; head -c 65532 /dev/zero; } > w/hiberfil.sys; umount w
# a normal Windows with hostile file names
truncate -s 64M odd.img; OL=$(losetup -f --show odd.img); LOOPS="$LOOPS $OL"
mkfs.ntfs -q -f -L Odd "$OL" 2>/dev/null; ntfs-3g "$OL" w
mkdir -p w/Windows/System32 "w/Users/Bo b/Down loads" w/Windows/Temp
# a name with a line break makes the scanner's output name "keep.txt" in the folder the repair runs from
mkdir -p /tmp/hf-decoy; echo "not Windows" > /tmp/hf-decoy/keep.txt
for n in "-rf" "x: y FOUND.exe" "$(printf 'esc\033[31mred.exe')" "$(printf 'new\nline.exe')" "a'b\"c.exe" '$(touch PWNED).exe' \
         "$(printf 'z\nkeep.txt')"; do
  printf '%s' "$EICAR" > "w/Users/Bo b/Down loads/$n"
done
echo "keep me" > "w/Users/Bo b/Down loads/notes.txt"
printf '%s' "$EICAR" > w/Windows/Temp/t.exe
umount w
SUMS() { sha256sum lin.img hib.img; }

echo "== A. check only, with a journal waiting to be replayed: nothing may change =="
SUMS > a0; MODE=scan UNBRICK_DEVICES="$LL $HL" run > A.out; SUMS > a1
chk "journal not replayed, hibernated Windows untouched (check only)" "cmp -s a0 a1"
chk "no raw errors or terminal codes on screen" "noraw A.out"

echo; echo "== B. unknown MODE falls back to check only =="
MODE=repair-please UNBRICK_DEVICES="$LL" run > B.out; SUMS > b1
chk "MODE=repair-please changes nothing" "cmp -s a0 b1"
chk "says check only" "grep -q 'Check only' B.out"

echo; echo "== C. disk says it is failing: nothing written, even in repair mode =="
PATH="$B/failing:$PATH" NOREBOOT=1 STICK="$B/stick" UNBRICK_DEVICES="$LL $HL" bash stick/ScanAndFix/offline-repair.sh </dev/null > C.out; SUMS > c1
chk "failing disks unchanged" "cmp -s a0 c1"
chk "warns that the disk is failing" "grep -q 'reports it is failing' C.out"
chk "no raw errors" "noraw C.out"

echo; echo "== D. hibernated Windows in repair mode =="
UNBRICK_DEVICES="$HL" run > D.out; sha256sum hib.img > d1
chk "hibernated Windows image unchanged" "[ \"\$(grep hib.img a0)\" = \"\$(cat d1)\" ]"
chk "told it is hibernated" "grep -q -i 'hibernated' D.out"
echo "   (same, with the hibernation probe tool broken, then missing)"
breaktool ntfs-3g.probe
UNBRICK_DEVICES="$HL" run > D2.out; sha256sum hib.img > d2
unbreak ntfs-3g.probe
chk "hibernated Windows unchanged when ntfs-3g.probe is broken" "[ \"\$(grep hib.img a0)\" = \"\$(cat d2)\" ]"
hide ntfs-3g.probe
UNBRICK_DEVICES="$HL" run > D3.out; sha256sum hib.img > d3
unhide
chk "hibernated Windows unchanged when ntfs-3g.probe is missing" "[ \"\$(grep hib.img a0)\" = \"\$(cat d3)\" ]"
chk "says it only looked" "grep -q 'only looks at it' D3.out && grep -q 'look only' D3.out"
chk "no raw errors" "noraw D.out && noraw D2.out && noraw D3.out"

echo; echo "== E. hostile file names in Windows =="
cd /tmp/hf-decoy; UNBRICK_DEVICES="$OL" STICK="$B/stick" PATH="$B/stub:$PATH" NOREBOOT=1 bash "$B/stick/ScanAndFix/offline-repair.sh" </dev/null > "$B/E.out"; cd "$B"
sed 's/^/    | /' E.out | grep -E 'FOUND|removed|flagged|left' | head -20
chk "no raw errors or terminal codes" "noraw E.out"
chk "no command ran from a file name" "[ ! -e /tmp/hf-decoy/PWNED ] && [ ! -e PWNED ]"
chk "a file outside Windows is never removed (line-break name trick)" "[ -f /tmp/hf-decoy/keep.txt ]"
ntfs-3g -o ro "$OL" w
chk "personal file kept" "grep -q 'keep me' 'w/Users/Bo b/Down loads/notes.txt'"
chk "plain-named viruses removed" "[ ! -e 'w/Users/Bo b/Down loads/-rf' ] && [ ! -e 'w/Users/Bo b/Down loads/x: y FOUND.exe' ]"
left=$(ls -A 'w/Users/Bo b/Down loads' | grep -v -c notes.txt)
chk "viruses with unusable names: left, and said so" "[ $left -ge 1 ] && grep -q \"names Unbrick can't handle safely\" E.out"
umount w
chk "locked copies made (same content shares one locked file)" "[ \$(ls stick/Quarantine/offline-*/*.zip 2>/dev/null | wc -l) -ge 1 ]"

echo; echo "== F. missing tools are reported plainly =="
hide e2fsck; breaktool zip
dd if=/dev/zero of=lin2.img bs=1M count=32 status=none; mkfs.ext4 -q -F lin2.img; L2=$(losetup -f --show lin2.img); LOOPS="$LOOPS $L2"
debugfs -w -R "ssv free_blocks_count 1" "$L2" >/dev/null 2>&1
truncate -s 64M z.img; ZL=$(losetup -f --show z.img); LOOPS="$LOOPS $ZL"; mkfs.ntfs -q -f "$ZL" 2>/dev/null; ntfs-3g "$ZL" w
mkdir -p w/Windows/System32 w/Users/C; printf '%s' "$EICAR" > w/Users/C/v.exe; umount w
UNBRICK_DEVICES="$L2 $ZL" run > F.out
unhide; unbreak zip
chk "missing e2fsck: not reported as disk damage" "grep -q 'could not be checked' F.out && ! grep -q 'could not be fully repaired' F.out"
ntfs-3g -o ro "$ZL" w; chk "broken zip: virus left in place, not deleted without a copy" "[ -f w/Users/C/v.exe ]"; umount w
chk "no raw errors" "noraw F.out"

echo; echo "== G. stick read-only, then stick full =="
truncate -s 8M ro.img; mkfs.vfat ro.img >/dev/null; RL=$(losetup -f --show ro.img); LOOPS="$LOOPS $RL"
mkdir -p rostick; mount "$RL" rostick; cp -r stick/ScanAndFix rostick/; mount -o remount,ro rostick
PATH="$B/stub:$PATH" NOREBOOT=1 MODE=scan UNBRICK_DEVICES="$LL" bash rostick/ScanAndFix/offline-repair.sh </dev/null > G1.out
chk "read-only stick: report kept in memory, said plainly" "grep -q \"can't be written to\" G1.out && noraw G1.out"
umount rostick
truncate -s 2M full.img; mkfs.vfat full.img >/dev/null; FL=$(losetup -f --show full.img); LOOPS="$LOOPS $FL"
mkdir -p fullstick; mount "$FL" fullstick; mkdir -p fullstick/ScanAndFix; cp stick/ScanAndFix/offline-repair.sh fullstick/ScanAndFix/
dd if=/dev/zero of=fullstick/fill bs=4k status=none 2>/dev/null; sync
PATH="$B/stub:$PATH" NOREBOOT=1 MODE=scan UNBRICK_DEVICES="$LL" bash fullstick/ScanAndFix/offline-repair.sh </dev/null > G2.out 2>&1
chk "full stick: finishes with no raw errors" "grep -q 'Summary' G2.out && noraw G2.out"
umount fullstick

echo; echo "== H. hostile loop-guard file, autorun without a stick =="
rm -f /tmp/hf-pwned; echo 'x[$(touch /tmp/hf-pwned)] tag' > stick/Reports/.offline-last-run
PATH="$B/stub:$PATH" HANDSFREE=1 NOREBOOT=1 MODE=scan STICK="$B/stick" UNBRICK_DEVICES="$LL" bash stick/ScanAndFix/offline-repair.sh </dev/null > H1.out
chk "mark file can't run commands" "[ ! -e /tmp/hf-pwned ]"
chk "still counted down" "grep -q 'Starting in' H1.out"
mkdir -p nostick nostub; cp stick/ventoy/autorun nostick/autorun
for c in blkid dmsetup; do printf '#!/bin/sh\nexit 2\n' > nostub/$c; chmod +x nostub/$c; done
PATH="$B/nostub:$B/stub:$PATH" bash nostick/autorun </dev/null > H2.out 2>&1
chk "autorun without a stick: one plain message, nothing run" "grep -q 'could not find its files' H2.out && noraw H2.out && ! grep -q 'Step 1' H2.out"

echo; echo "== result: $PASS passed, $FAIL failed =="
[ -n "$SHOW" ] && for f in *.out; do echo "----- $f"; cat -v "$f"; done
cd /; cleanup; rm -rf "$B" /tmp/hf-decoy /tmp/hf-pwned
[ $FAIL = 0 ]
VMEOF
