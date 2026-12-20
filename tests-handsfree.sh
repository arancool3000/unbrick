#!/bin/bash
# Test hands-free boot repair (ventoy/ and ScanAndFix/offline-repair.sh) inside the Lima test VM "rstest".
# Run on the Mac:  bash tests-handsfree.sh
# Builds, inside the VM only, small disk images on loop devices: a broken Linux system, a Windows disk with test
# viruses, a Windows EFI partition with damaged start-up files, and a fake Unbrick stick. Then:
#   1. check only (MODE=scan): every image must be bit-for-bit unchanged
#   2. repair: file system fixed, damaged packages restored from Prepared/, initramfs + GRUB rebuilt, viruses
#      quarantined (removed only outside Windows' own folders), the stick never touched, no raw errors on screen
#   3. a Linux whose C library is destroyed (can't run programs) is brought back from the stored packages
#   4. autorun finds the stick, counts down; a second start within 20 minutes switches off instead (loop guard)
#   5. install-handsfree.sh patches the real SystemRescue ISO's menus
# SystemRescue itself (x86) cannot boot on this ARM Mac, so the boot path (Ventoy -> SystemRescue -> autorun) is untested.
VM=${VM:-rstest}
SRC="$(cd "$(dirname "$0")" && pwd)"
ISO="${ISO:-${REPAIRSTICK_HOME:-$HOME/RepairStick}/downloads/systemrescue-13.04-amd64.iso}"
# everything runs in a private set of mounts, so nothing the test opens is seen by other programs in the VM
limactl shell "$VM" -- sudo env SRC="$SRC" ISO="$ISO" unshare --mount --propagation private bash -s <<'VMEOF'
set -u
B=/root/hftest; PASS=0; FAIL=0
ok()   { echo "  PASS: $*"; PASS=$((PASS+1)); }
bad()  { echo "  FAIL: $*"; FAIL=$((FAIL+1)); }
chk()  { if eval "$2"; then ok "$1"; else bad "$1"; fi; }
LOOPS=""
cleanup() {
  for m in $(findmnt -rn -o TARGET | grep "^$B/" | sort -r); do umount "$m" 2>/dev/null || umount -l "$m"; done
  for l in $LOOPS; do losetup -d "$l" 2>/dev/null; done
}
trap cleanup EXIT
cleanup; rm -rf "$B"; mkdir -p "$B"; cd "$B"
[ "$(df -Pm /root | awk 'NR==2{print $4}')" -gt 1000 ] || { echo "  not enough free space in the VM (need 1 GB)"; exit 1; }
EICAR='X5O!P%@AP[4\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*'

echo "== building the test stick and disks (inside the VM only) =="
mkdir -p stick; (cd "$SRC" && tar --exclude=.git -cf - .) | tar -C stick -xf -
mkdir -p stick/Tools/clamav-db stick/Reports stick/Quarantine
printf '%s' "$EICAR" > e.txt; printf '%s\n' "$EICAR" > e2.txt   # two different test "viruses"
for e in e.txt e2.txt; do echo "$(md5sum $e | cut -d' ' -f1):$(wc -c < $e):Unbrick.Test.EICAR"; done > stick/Tools/clamav-db/test.hdb
mkdir -p stub; for c in reboot poweroff systemctl efibootmgr; do printf '#!/bin/sh\necho "STUB %s $*" >> %s/stub.log\n' "$c" "$B" > stub/$c; chmod +x stub/$c; done

# --- Linux system image: the packages a working system needs, copied from this VM (not the whole VM) ---
KV=$(uname -r)
truncate -s 900M linux.img; mkfs.ext4 -q -F -L testroot linux.img
LL=$(losetup -f --show linux.img); LOOPS="$LOOPS $LL"
mkdir -p r; mount "$LL" r
for d in bin sbin lib; do ln -s usr/$d r/$d; done
mkdir -p r/usr/bin r/usr/sbin r/usr/lib r/var/lib r/boot r/dev r/proc r/sys r/run r/tmp r/root r/home r/mnt r/var/log r/var/cache/apt/archives/partial
WANT="$(dpkg-query -W -f='${Package} ${Priority}\n' | awk '$2=="required"{print $1}') python3-minimal libpython3.12-stdlib initramfs-tools grub-common nano xxd apt clamav linux-image-$KV linux-modules-$KV"
apt-cache depends --recurse --no-recommends --no-suggests --no-conflicts --no-breaks --no-replaces --no-enhances $WANT 2>/dev/null | grep -v -e '^ ' -e '<' | sort -u |
  while read -r p; do dpkg-query -W -f='${db:Status-Abbrev}|${Package}\n' "$p" 2>/dev/null; done | awk -F'|' '$1 ~ /^ii/ {print $2}' | sort -u > pkgs.txt
while read -r p; do dpkg -L "$p" 2>/dev/null; done < pkgs.txt | sort -u > files.txt
tar --no-recursion -cf - -T files.txt 2>/dev/null | tar -C r --keep-directory-symlink -xf - 2>/dev/null
cp -a /etc r/; cp -a /var/lib/dpkg r/var/lib/
for f in vmlinuz-$KV config-$KV System.map-$KV; do cp -a /boot/$f r/boot/ 2>/dev/null; done
mkdir -p r/boot/grub; cp /boot/grub/grub.cfg r/boot/grub/ 2>/dev/null
chmod 1777 r/tmp
echo "  test system: $(wc -l < pkgs.txt) packages, $(du -sh r | cut -f1)"
# the package fingerprints: keep only files that exist in this copy (so only what we break below shows up)
for f in r/var/lib/dpkg/info/*.md5sums; do (cd r && while IFS= read -r l; do [ -e "${l#*  }" ] && echo "$l"; done < "../$f"; true) > "$f.new"; mv "$f.new" "$f"; done
# stub dmesg (diverted, like a real local change): the VM's kernel log lists other testers' loop disks
printf '/usr/bin/dmesg\n/usr/bin/dmesg.distrib\n:\n' >> r/var/lib/dpkg/diversions
printf '#!/bin/sh\nexit 0\n' > r/usr/bin/dmesg
echo "unbrick-testpc" > r/etc/hostname
sync
# break it
dd if=/dev/urandom of=r/usr/bin/xxd bs=1 count=200 seek=1000 conv=notrunc status=none   # changed contents
rm -f r/usr/bin/nano                                                                       # missing program
rm -f "r/boot/initrd.img-$KV"                                                              # start-up file gone
echo "deadbeef" > r/boot/grub/grub.cfg                                                     # start menu ruined
echo "orphan" > r/orphan.txt; sync; umount r
debugfs -w -R "unlink /orphan.txt" "$LL" >/dev/null 2>&1                                    # file system error
debugfs -w -R "ssv free_blocks_count 12345" "$LL" >/dev/null 2>&1
mkdir -p "stick/Prepared/unbrick-testpc/debs"; (cd "stick/Prepared/unbrick-testpc/debs" && apt-get download -qq xxd nano 2>/dev/null)

# --- Windows disk ---
truncate -s 300M win.img; WL=$(losetup -f --show win.img); LOOPS="$LOOPS $WL"
mkfs.ntfs -q -f -L Windows "$WL" 2>/dev/null; mkdir -p w; ntfs-3g "$WL" w
mkdir -p w/Windows/System32/config w/Windows/System32/Tasks w/Windows/Temp w/Windows/WinSxS w/Users/Bob/Downloads w/ProgramData "w/Program Files"
echo '<pending/>' > w/Windows/WinSxS/pending.xml
printf '%s' "$EICAR" > w/Users/Bob/Downloads/invoice.pdf.exe
printf '%s\n' "$EICAR" > w/Windows/System32/Tasks/evil.dll
echo "Bob's thesis" > w/Users/Bob/Downloads/thesis.txt
umount w
# --- Windows EFI partition with a damaged BCD ---
truncate -s 64M esp.img; EL=$(losetup -f --show esp.img); LOOPS="$LOOPS $EL"
mkfs.vfat -n ESP "$EL" >/dev/null; mkdir -p e; mount "$EL" e; mkdir -p e/EFI/Microsoft/Boot
head -c 8192 /dev/urandom > e/EFI/Microsoft/Boot/BCD; echo x > e/EFI/Microsoft/Boot/bootmgfw.efi; umount e
# --- a second stick (Ventoy's own partition, label VTOYEFI): must never be touched even when listed ---
truncate -s 64M fakestick.img; SL=$(losetup -f --show fakestick.img); LOOPS="$LOOPS $SL"
mkfs.vfat -n VTOYEFI "$SL" >/dev/null
DEVS="$LL $WL $EL $SL"
SUMS() { sha256sum linux.img win.img esp.img fakestick.img; }

echo; echo "== 1. check only: nothing may change =="
SUMS > before.sum
PATH="$B/stub:$PATH" MODE=scan NOREBOOT=1 UNBRICK_DEVICES="$DEVS" STICK="$B/stick" bash stick/ScanAndFix/offline-repair.sh </dev/null > scan.out
SUMS > after.sum
chk "check-only run leaves every disk image unchanged" "cmp -s before.sum after.sum"
chk "check-only run sees the file system errors"    "grep -q 'has errors' scan.out"
chk "check-only run finds Linux and Windows"         "grep -q 'Linux found' scan.out && grep -q 'Windows found' scan.out"
chk "check-only run finds the broken start-up files" "grep -q 'initramfs) missing' scan.out"
chk "the fake stick is never listed"                 "! grep -q \"$SL\" scan.out"

echo; echo "== 2. repair =="
PATH="$B/stub:$PATH" NOREBOOT=1 UNBRICK_DEVICES="$DEVS" STICK="$B/stick" bash stick/ScanAndFix/offline-repair.sh </dev/null > fix.out
cat fix.out | sed 's/^/    | /'
chk "no raw errors or tracebacks on screen" "! grep -q -i -E 'traceback|command not found|No such file|permission denied|: line [0-9]+' fix.out"
chk "file system now clean"                  "e2fsck -f -n $LL >/dev/null 2>&1"
mount "$LL" r
chk "xxd restored from the stored package"   "echo hi | chroot r xxd >/dev/null 2>&1"
chk "nano restored from the stored package"  "[ -x r/usr/bin/nano ]"
chk "initramfs rebuilt"                       "[ -s r/boot/initrd.img-$KV ]"
chk "GRUB menu rebuilt (or honestly reported)" "grep -q menuentry r/boot/grub/grub.cfg || grep -q 'menu could not be rebuilt' fix.out"
chk "Linux Scan & Fix ran inside (its report on the stick)" "ls stick/Reports/unbrick-testpc-*.txt >/dev/null 2>&1"
chk "Linux Scan & Fix ran to the end inside"   "grep -q 'Report saved to /run/unbrick/Reports' fix.out"
chk "nothing left mounted inside the system"  "! findmnt -rn -o TARGET | grep -q '^/run/unbrick-offline/'"
umount r
ntfs-3g -o ro "$WL" w
chk "Windows virus in Downloads removed"      "[ ! -f w/Users/Bob/Downloads/invoice.pdf.exe ]"
chk "Windows system-folder hit left in place" "[ -f w/Windows/System32/Tasks/evil.dll ]"
chk "personal file untouched"                 "grep -q thesis w/Users/Bob/Downloads/thesis.txt"
umount w
chk "locked copies in Quarantine"             "[ \$(ls stick/Quarantine/offline-*/*.zip 2>/dev/null | wc -l) -ge 2 ]"
chk "BCD damage reported with Hiren's steps"  "grep -q 'BCD) are damaged' fix.out && grep -q 'bcdboot C:' stick/Reports/offline-repair-*.txt"
chk "unfinished Windows updates reported"     "grep -q 'installing updates' fix.out"
chk "fake stick untouched"                    "grep fakestick.img before.sum | cut -d' ' -f1 | grep -q \$(sha256sum fakestick.img | cut -d' ' -f1)"
chk "no reboot requested with NOREBOOT=1"     "! grep -q -E 'STUB (reboot|systemctl reboot)' stub.log 2>/dev/null"

echo; echo "== 3. a Linux that can't run programs (C library destroyed) =="
mount "$LL" r; LIBC=$(readlink -f r/usr/lib/aarch64-linux-gnu/libc.so.6); LIBC=${LIBC#$B/r}
truncate -s 0 "r$LIBC"; sync; umount r
(cd stick/Prepared/unbrick-testpc/debs && apt-get download -qq libc6 2>/dev/null)
PATH="$B/stub:$PATH" NOREBOOT=1 UNBRICK_DEVICES="$LL" STICK="$B/stick" bash stick/ScanAndFix/offline-repair.sh </dev/null > libc.out
chk "noticed it can't run programs"           "grep -q \"can't run programs\" libc.out"
chk "brought back from the stored packages"   "grep -q 'can run programs again' libc.out"
mount "$LL" r; chk "libc works again" "chroot r /bin/true"; umount r

echo; echo "== 4. autorun and the repair-loop guard =="
rm -f stick/Reports/.offline-last-run "$B/stub.log"
cp "$SRC/ventoy/autorun" stick/autorun      # where build.sh puts it: the top of the stick
PATH="$B/stub:$PATH" UNBRICK_DEVICES="$EL" MODE=scan bash stick/autorun </dev/null > ar1.out 2>&1
chk "autorun found the stick and ran the repair" "grep -q 'Step 5 of 5' ar1.out"
chk "autorun counted down before starting"       "grep -q 'Starting in' ar1.out"
chk "autorun restarts the computer afterwards"   "grep -q -E 'STUB (systemctl reboot|reboot)' stub.log"
PATH="$B/stub:$PATH" UNBRICK_DEVICES="$EL" bash stick/autorun </dev/null > ar2.out 2>&1
chk "second start within 20 min: no repair"      "grep -q 'already repaired this computer' ar2.out && ! grep -q 'Step 1 of 5' ar2.out"
chk "second start switches off instead"          "grep -q -E 'STUB (systemctl poweroff|poweroff)' stub.log"

echo; echo "== 5. install-handsfree.sh with the real SystemRescue ISO =="
if [ -f "$ISO" ]; then
  mkdir -p fs; ln -sf "$ISO" fs/systemrescue-13.04-amd64.iso; : > fs/rescuezilla-2.6.2-64bit.noble.iso
  bash "$SRC/ventoy/install-handsfree.sh" "$B/fs" systemrescue-13.04-amd64.iso > ih.out
  chk "both SystemRescue menus patched"     "grep -q 'ar_source=/dev/mapper/VentoyPart ar_nowait' fs/ventoy/unbrick-sysrescue-grub.cfg && grep -q 'ar_source=/dev/mapper/VentoyPart ar_nowait' fs/ventoy/unbrick-sysrescue-syslinux.cfg"
  chk "only the first entry autoruns"       "[ \$(grep -c ar_source fs/ventoy/unbrick-sysrescue-grub.cfg) = 1 ] && [ \$(grep -c ar_source fs/ventoy/unbrick-sysrescue-syslinux.cfg) = 1 ]"
  chk "ventoy.json valid and names the ISO" "python3 -c 'import json,sys; j=json.load(open(\"fs/ventoy/ventoy.json\")); assert {\"VTOY_DEFAULT_IMAGE\":\"/systemrescue-13.04-amd64.iso\"} in j[\"control\"]; assert len(j[\"conf_replace\"])==2'"
  chk "autorun placed at the top of the stick" "[ -x fs/autorun ]"
  : > fs/empty.iso; bash "$SRC/ventoy/install-handsfree.sh" "$B/fs" empty.iso > ih2.out
  chk "unreadable ISO: conf_replace left out, stick still boots" "python3 -c 'import json; j=json.load(open(\"fs/ventoy/ventoy.json\")); assert \"conf_replace\" not in j'"
else echo "  (SystemRescue ISO not found: skipped)"; fi

echo; echo "== result: $PASS passed, $FAIL failed =="
cd /; cleanup; rm -rf "$B"
[ $FAIL = 0 ]
VMEOF
