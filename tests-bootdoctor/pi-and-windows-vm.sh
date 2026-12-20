#!/bin/bash
# Raspberry Pi SD card image (boot FAT + root ext4) with a wrong root=PARTUUID, and a Windows-style EFI partition.
# Run as root in a Linux VM: bash pi-and-windows-vm.sh <workdir>
set -u
W=$1; mkdir -p "$W"; HERE=$(cd "$(dirname "$0")" && pwd); BD="$HERE/../ScanAndFix/bootdoctor.py"
export UNBRICK_STICK=$W/stick; rm -rf $UNBRICK_STICK; mkdir -p $UNBRICK_STICK
PASS=0; FAIL=0
ok()  { echo "   PASS $*"; PASS=$((PASS+1)); }
bad() { echo "   FAIL $*"; FAIL=$((FAIL+1)); }
doc() { MODE=$1 python3 "$BD" doctor --disk "$L" 2>&1 | tee "$W/out.txt" | sed 's/^/      | /' >&2; }
has() { grep -q -- "$1" "$W/out.txt"; }

echo "== Raspberry Pi card, cmdline.txt root=PARTUUID from another card"
rm -f "$W/pi.img"; truncate -s 300M "$W/pi.img"
printf 'label: dos\nlabel-id: 0x1a2b3c4d\nsize=64M, type=c\ntype=83\n' | sfdisk -q "$W/pi.img"
L=$(losetup -fP --show "$W/pi.img"); udevadm settle; sleep 1
mkfs.vfat -n bootfs ${L}p1 >/dev/null; mkfs.ext4 -q -L rootfs ${L}p2
mkdir -p /mnt/bdp; mount ${L}p1 /mnt/bdp
head -c 3000000 /dev/urandom > /mnt/bdp/kernel8.img; head -c 30000 /dev/urandom > /mnt/bdp/bcm2711-rpi-4-b.dtb; mkdir /mnt/bdp/overlays
printf '# Pi settings\n[pi4]\narm_boost=1\n[all]\ndtparam=audio=on\ncamera_auto_detect=1\n' > /mnt/bdp/config.txt
echo "console=serial0,115200 console=tty1 root=PARTUUID=deadbeef-02 rootfstype=ext4 fsck.repair=yes rootwait" > /mnt/bdp/cmdline.txt
umount /mnt/bdp; mount ${L}p2 /mnt/bdp
mkdir -p /mnt/bdp/etc /mnt/bdp/usr/bin /mnt/bdp/lib/modules/6.6.51+rpt-rpi-v8/kernel /mnt/bdp/boot/firmware
cp /bin/sh /mnt/bdp/usr/bin/sh
printf 'proc /proc proc defaults 0 0\nPARTUUID=deadbeef-01 /boot/firmware vfat defaults 0 2\nPARTUUID=deadbeef-02 / ext4 defaults,noatime 0 1\n' > /mnt/bdp/etc/fstab
printf 'PRETTY_NAME="Raspberry Pi OS (test)"\nID=debian\n' > /mnt/bdp/etc/os-release
umount /mnt/bdp
doc scan
has "(Raspberry Pi)" && ok "recognised as a Pi card" || bad "not recognised as Pi"
has "root=PARTUUID=deadbeef-02, but the system partition is PARTUUID=1a2b3c4d-02" && ok "wrong PARTUUID in cmdline found" || bad "cmdline PARTUUID"
has "opens / from PARTUUID=deadbeef-02" && ok "wrong PARTUUID in fstab found" || bad "fstab PARTUUID"
has "kernel8.img" && ok "kernel*.img seen" || bad "kernel img"
doc auto; doc scan; has "BROKEN" && bad "still broken after fix" || ok "all fixed"
mount ${L}p1 /mnt/bdp; grep -q "root=PARTUUID=1a2b3c4d-02" /mnt/bdp/cmdline.txt && ok "cmdline now right" || bad "cmdline not fixed"; umount /mnt/bdp
mount ${L}p2 /mnt/bdp; grep -q "PARTUUID=1a2b3c4d-01" /mnt/bdp/etc/fstab && ok "fstab boot now right" || bad "fstab not fixed"; umount /mnt/bdp
python3 "$BD" undo > "$W/out.txt" 2>&1
mount ${L}p1 /mnt/bdp; grep -q "deadbeef-02" /mnt/bdp/cmdline.txt && ok "undo restored cmdline" || bad "undo cmdline"
echo "kernel=kernel9.img" >> /mnt/bdp/config.txt; printf 'console=tty1\nroot=PARTUUID=1a2b3c4d-02 rootwait\n' > /mnt/bdp/cmdline.txt
echo "this is not a setting" >> /mnt/bdp/config.txt; umount /mnt/bdp
doc scan; has "kernel=kernel9.img" && ok "missing kernel= file found" || bad "kernel= not checked"
has "more than one line" && ok "two-line cmdline found" || bad "multi-line cmdline"
has "line(s) the Pi won't understand" && ok "junk config line found" || bad "junk not found"
doc auto; doc scan; has "kernel=kernel9.img" && bad "kernel= still there" || ok "kernel= line switched off"
has "more than one line" && bad "cmdline still 2 lines" || ok "cmdline joined"
rm -rf $UNBRICK_STICK/Undo; losetup -d $L

echo "== Windows EFI partition with a damaged BCD (repair hands over to winrecover.sh)"
rm -f "$W/win.img"; truncate -s 120M "$W/win.img"
printf 'label: gpt\nsize=100M, type=U\n' | sfdisk -q "$W/win.img"
L=$(losetup -fP --show "$W/win.img"); udevadm settle; sleep 1; mkfs.vfat ${L}p1 >/dev/null
mount ${L}p1 /mnt/bdp; mkdir -p /mnt/bdp/EFI/Microsoft/Boot; head -c 200000 /dev/urandom > /mnt/bdp/EFI/Microsoft/Boot/bootmgfw.efi
echo "garbage" > /mnt/bdp/EFI/Microsoft/Boot/BCD; umount /mnt/bdp
doc scan; has "Windows (start-up files only)" && ok "Windows found from its EFI files" || bad "windows not found"
has "damaged (not a valid settings file)" && ok "bad BCD found" || bad "BCD"
doc auto; has "No Windows was found" && ok "auto handed over to Windows Recover (which needs the Windows partition)" || bad "winrecover not called"
rm -rf $UNBRICK_STICK/Undo; losetup -d $L

echo "== Windows disk (EFI + NTFS) with a damaged BCD: fixed through winrecover.sh, then undone"
rm -f "$W/win2.img"; truncate -s 300M "$W/win2.img"
printf 'label: gpt\nsize=100M, type=U\ntype=EBD0A0A2-B9E5-4433-87C0-68B6B72699C7\n' | sfdisk -q "$W/win2.img"
L=$(losetup -fP --show "$W/win2.img"); udevadm settle; sleep 1; mkfs.vfat ${L}p1 >/dev/null; mkntfs -Q -q ${L}p2
mount ${L}p1 /mnt/bdp; mkdir -p /mnt/bdp/EFI/Microsoft/Boot; head -c 200000 /dev/urandom > /mnt/bdp/EFI/Microsoft/Boot/bootmgfw.efi
echo "garbage" > /mnt/bdp/EFI/Microsoft/Boot/BCD; umount /mnt/bdp
ntfs-3g ${L}p2 /mnt/bdp; mkdir -p /mnt/bdp/Windows/System32/config /mnt/bdp/Windows/Boot/EFI
head -c 200000 /dev/urandom > /mnt/bdp/Windows/Boot/EFI/bootmgfw.efi; { printf regf; head -c 8000 /dev/zero; } > /mnt/bdp/Windows/Boot/EFI/BCD; umount /mnt/bdp
doc scan; has "== Windows on" && ok "Windows partition found" || bad "no Windows partition"
has "damaged (not a valid settings file)" && ok "bad BCD found" || bad "BCD"
doc auto; has "FIXED ran Windows Recover" && ok "Windows Recover fixed it" || bad "winrecover fix"
doc scan; has "BCD) are on" && ok "BCD good after fix" || bad "BCD still bad"
python3 "$BD" undo > "$W/out.txt" 2>&1; sed 's/^/      u /' "$W/out.txt"
mount ${L}p1 /mnt/bdp; grep -q garbage /mnt/bdp/EFI/Microsoft/Boot/BCD && ok "undo put the old BCD back (through winrecover)" || bad "undo of winrecover"; umount /mnt/bdp
for n in $(efibootmgr | sed -n "s/^Boot\([0-9A-F]*\)\* Windows Boot Manager.*/\1/p"); do efibootmgr -q -b $n -B; done
rm -rf $UNBRICK_STICK/Undo; losetup -d $L
echo; echo "RESULT: $PASS passed, $FAIL failed"
