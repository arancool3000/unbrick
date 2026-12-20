#!/bin/bash
# Start the tiny rescue system in QEMU and drive its menu through the serial port, like a person would.
#
#   bash rescue-tiny/test-tiny.sh [OUT] [ARCH]     OUT from build-tiny.sh (default rescue-tiny-out), ARCH arm64|amd64
#
# The test machine gets two disks: a FAT "USB stick" (marker file + tiny system + Unbrick's ScanAndFix) and an
# ext4 "internal disk" with a deliberately damaged file system. It passes if, in order: our /init finds the stick
# by its marker, opens the tools file and hands over; the Unbrick menu appears; "Look at the disks" names the
# stick and reports the damaged disk; "Switch off" ends the machine. The whole serial log is kept as proof.
# UEFI=/path/to/grubaa64.efi (or grubx64.efi): start the whole chain instead, firmware -> GRUB (Debian's signed
# one, put on the stick as EFI/BOOT/BOOTAA64.EFI) -> grub-tiny-ARCH.cfg -> kernel -> /init -> menu.
# Needs: qemu-system-aarch64 (or -x86_64), dosfstools, mtools, e2fsprogs. Runs without root.
set -u
OUT=${1:-rescue-tiny-out}; ARCH=${2:-arm64}
HERE=$(cd "$(dirname "$0")" && pwd); REPO=$(cd "$HERE/.." && pwd)
T=${T:-$(dirname "$OUT")/tiny-test-$ARCH}; rm -rf "$T"; mkdir -p "$T"
TINY=$OUT/unbrick/tiny
[ -f "$TINY/vmlinuz-$ARCH" ] || { echo "No tiny system in $OUT: build it first (build-tiny.sh $ARCH $OUT)"; exit 1; }
PASS=0; FAIL=0; ok() { echo "  PASS: $*"; PASS=$((PASS+1)); }; bad() { echo "  FAIL: $*"; FAIL=$((FAIL+1)); }

echo "== the stick: a plain FAT32 disk image with the marker file, the tiny system and ScanAndFix"
truncate -s 300M "$T/stick.img"; mkfs.vfat -F 32 -n UNBRICK "$T/stick.img" >/dev/null
export MTOOLS_SKIP_CHECK=1
mmd -i "$T/stick.img" ::/unbrick ::/unbrick/tiny ::/Reports
echo "Unbrick stick marker" > "$T/unbrick-stick.txt"; mcopy -i "$T/stick.img" "$T/unbrick-stick.txt" ::/unbrick/
mcopy -i "$T/stick.img" "$TINY"/*-"$ARCH"* ::/unbrick/tiny/
mcopy -s -i "$T/stick.img" "$REPO/ScanAndFix" ::/ 2>/dev/null || true

if [ -n "${UEFI:-}" ]; then
  echo "== UEFI chain: GRUB as the stick's start-up program, the tiny entries as its menu"
  B=BOOTAA64.EFI; [ "$ARCH" = amd64 ] && B=BOOTX64.EFI
  mmd -i "$T/stick.img" ::/EFI ::/EFI/BOOT ::/EFI/debian; mcopy -i "$T/stick.img" "$UEFI" "::/EFI/BOOT/$B"
  { echo "set timeout=3"; echo "set default=0"; echo "source /unbrick/tiny/grub-tiny-$ARCH.cfg"; } > "$T/grub.cfg"
  mcopy -i "$T/stick.img" "$T/grub.cfg" ::/EFI/debian/grub.cfg
fi
echo "== the internal disk: ext4 with a damaged file system (a folder with a wrong link count, so e2fsck -n complains)"
truncate -s 64M "$T/disk.img"; mkfs.ext4 -q -F -L HOMEDISK "$T/disk.img"
debugfs -w -R "set_inode_field <11> links_count 7" "$T/disk.img" >/dev/null 2>&1   # lost+found: wrong link count
e2fsck -fn "$T/disk.img" >/dev/null 2>&1 && { echo "could not damage the test disk"; exit 1; }

case $ARCH in
  arm64) Q=(qemu-system-aarch64 -M virt -cpu max -m 1024); CON=ttyAMA0 ;;
  amd64) Q=(qemu-system-x86_64 -m 1024); CON=ttyS0 ;;
esac
# the menu's answers, typed into the serial port with pauses: 3 = look at the disks, Enter = back, 8 = switch off
feed() {
  i=0; while [ $i -lt 300 ] && ! grep -q "Choose 1-8" "$T/serial.log" 2>/dev/null; do sleep 1; i=$((i+1)); done
  sleep 2; echo 3
  i=0; while [ $i -lt 120 ] && ! grep -q "Press Enter to go back" "$T/serial.log"; do sleep 1; i=$((i+1)); done
  sleep 1; echo; sleep 3; echo 8; sleep 60
}
echo "== start it (software emulation: allow a minute or two)"
START=$(date +%s)
if [ -n "${UEFI:-}" ]; then
  case $ARCH in arm64) FW=/usr/share/AAVMF/AAVMF_CODE.no-secboot.fd; [ -f "$FW" ] || FW=/usr/share/AAVMF/AAVMF_CODE.fd ;;
                amd64) FW=/usr/share/OVMF/OVMF_CODE_4M.fd ;; esac
  BOOT=(-bios "$FW")
  [ "$ARCH" = arm64 ] && { cp /usr/share/AAVMF/AAVMF_VARS.fd "$T/vars.fd"; BOOT=(-drive if=pflash,format=raw,readonly=on,file="$FW" -drive if=pflash,format=raw,file="$T/vars.fd"); }
else
  BOOT=(-kernel "$TINY/vmlinuz-$ARCH" -initrd "$TINY/initrd-$ARCH.img" -append "console=$CON quiet loglevel=3 unbrick.wait=30")
fi
feed | timeout 420 "${Q[@]}" -nographic -no-reboot -nic none "${BOOT[@]}" \
  -drive file="$T/stick.img",if=virtio,format=raw -drive file="$T/disk.img",if=virtio,format=raw > "$T/serial.log" 2>&1
echo "   it ran for $(( $(date +%s) - START )) s; serial log: $T/serial.log"
L=$T/serial.log
grep -q "3/5 stick: found on /dev/vd" "$L" && ok "/init found the stick by its marker file" || bad "/init did not find the stick"
grep -q "4/5 tools:" "$L" && grep -q "5/5 hand over" "$L" && ok "tools file opened and handed over" || bad "no hand-over"
grep -q "UNBRICK  -  tiny rescue system" "$L" && ok "the Unbrick menu appeared" || bad "no menu"
grep -Eq "Disk /dev/vda.*the Unbrick stick" "$L" && ok "the disk view names the stick" || bad "the disk view did not mark the stick"
grep -Eq "HOMEDISK|/dev/vdb .*ext4.*has errors" "$L" && grep -q "has errors" "$L" && ok "the damaged internal disk was reported" || bad "damaged disk not reported"
grep -q "Switching off" "$L" && grep -Eq "reboot: Power down|Power down" "$L" && ok "switched off cleanly" || bad "did not switch off"
echo "== $PASS passed, $FAIL failed"
[ $FAIL = 0 ]
