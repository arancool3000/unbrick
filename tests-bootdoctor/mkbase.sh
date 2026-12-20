#!/bin/bash
# builds base.img: GPT, p1 ESP (FAT), p2 Debian bookworm root (ext4), GRUB installed to the ESP
set -e
cd "$(dirname "$0")"
rm -f base.img; truncate -s 2600M base.img
sfdisk -q base.img <<P
label: gpt
size=200M, type=U
type=L
P
L=$(losetup -fP --show base.img); partx -u $L 2>/dev/null; udevadm settle; sleep 1; ls -l ${L}p1
mkfs.vfat -n EFI ${L}p1 >/dev/null; mkfs.ext4 -q -L root ${L}p2
M=/mnt/bdbase; mkdir -p $M; mount ${L}p2 $M
rmdir $M/lost+found; mkdir -p /var/tmp/bd; TMPDIR=/var/tmp/bd mmdebstrap --variant=minbase --include=linux-image-arm64,grub-efi-arm64,initramfs-tools,systemd-sysv,udev,e2fsprogs,dosfstools bookworm $M http://deb.debian.org/debian
RU=$(blkid -s UUID -o value ${L}p2); EU=$(blkid -s UUID -o value ${L}p1)
printf 'UUID=%s / ext4 errors=remount-ro 0 1\nUUID=%s /boot/efi vfat umask=0077 0 1\n' $RU $EU > $M/etc/fstab
mkdir -p $M/boot/efi; mount ${L}p1 $M/boot/efi
for d in dev dev/pts proc sys run; do mount --bind /$d $M/$d; done
chroot $M grub-install --target=arm64-efi --efi-directory=/boot/efi --bootloader-id=debian --no-nvram
chroot $M update-grub
rm -rf $M/var/cache/apt/archives/*.deb
for d in run sys proc dev/pts dev boot/efi; do umount $M/$d; done
umount $M; losetup -d $L; echo BUILT
