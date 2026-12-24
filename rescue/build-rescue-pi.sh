#!/bin/bash
# Build Unbrick's rescue system for the Raspberry Pi 4, 400, 5, 500 and 500+.
#
#   sudo rescue/build-rescue-pi.sh [OUT]
#
# Needs a Debian 13 (or newer) arm64 computer or container, as root, with: mmdebstrap squashfs-tools zstd
# (On an amd64 computer it also needs qemu-user-static, and takes much longer.)
#
# Writes into OUT (default ./rescue-pi-out), ready to be copied onto a FAT32 memory card or USB stick next to ScanAndFix:
#   config.txt                 what a Pi's own start-up program reads first; everything else it names is in unbrick/live-pi
#   start4.elf, fixup4.dat     the Pi 4 and 400 need these at the top. (A Pi 5, 500 or 500+ has them built in.)
#   unbrick/live-pi/           kernel8.img, initramfs8, cmdline.txt, *.dtb, overlays/, filesystem.squashfs
#   unbrick/unbrick-stick.txt  the marker file (the same one as on a PC stick)
# None of these names is used by the PC rescue system (EFI/, unbrick/live, unbrick/live-arm64), so one stick can hold both.
#
# It is build-rescue.sh's system (packages.txt minus pi/packages-skip.txt, and rootfs/) with three differences: Raspberry
# Pi's own kernel instead of Debian's, pi/rootfs on top (a first screen that waits for a choice), and no graphical app.
# UEFI, shim and GRUB have no part in this: a Pi has none of them.
set -euo pipefail
OUT=$(mkdir -p "${1:-$PWD/rescue-pi-out}" && cd "${1:-$PWD/rescue-pi-out}" && pwd)
HERE=$(cd "$(dirname "$0")" && pwd)
SUITE=${SUITE:-trixie}
MIRROR=${MIRROR:-http://deb.debian.org/debian}
SECURITY=${SECURITY:-http://security.debian.org/debian-security}
RPI=${RPI:-http://archive.raspberrypi.com/debian}
WORK=${WORK:-/var/tmp/unbrick-rescue-pi}
LIVE=unbrick/live-pi
[ "$(id -u)" = 0 ] || { echo "Building the rescue system needs root: sudo $0 $*"; exit 1; }
for c in mmdebstrap mksquashfs; do
  command -v "$c" >/dev/null || { echo "Missing $c. Install: apt-get install mmdebstrap squashfs-tools zstd"; exit 1; }
done

list() { sed 's/#.*//' "$1" | awk "$2"; }
PKGS=$( { list "$HERE/packages.txt" 'NF==1{print $1} NF==2 && $2=="[arm64]"{print $1}' | grep -v -x -F -f <(list "$HERE/pi/packages-skip.txt" 'NF{print $1}')
          echo linux-image-rpi-v8; echo raspi-firmware
          echo systemd-timesyncd; } | sort -u | paste -sd, -)   # most Pis have no clock that runs unplugged, and downloads need the right date
COMP="main contrib non-free-firmware"
KEYRING=(); [ -f /usr/share/keyrings/debian-archive-keyring.gpg ] && KEYRING=(--keyring=/usr/share/keyrings/debian-archive-keyring.gpg)

# unbrick-start's own functions (everything before it starts doing things), for the Pi's menu
START="$HERE/rootfs/usr/local/sbin/unbrick-start"
rm -rf "$WORK.lib"; mkdir -p "$WORK.lib"
sed '/^# ---------- start ----------$/,$d' "$START" > "$WORK.lib/functions.sh"
[ "$(wc -l < "$WORK.lib/functions.sh")" -lt "$(wc -l < "$START")" ] || { echo "unbrick-start has changed: its \"start\" line is gone, so its functions can't be shared with the Pi's menu."; exit 1; }
for f in screen_setup find_stick make_writable net_status reports_where ask pause show_report wifi recover_files command_line can_undo undo_repair; do
  grep -q "^$f() *{" "$WORK.lib/functions.sh" || { echo "unbrick-start has changed: $f, which the Pi's menu uses, is gone."; exit 1; }
done

unmount_work() {   # as in build-rescue.sh: never delete through something still mounted in the build root
  local m
  for m in $(findmnt -rn -o TARGET | grep "^$WORK/" | sort -r); do umount "$m" 2>/dev/null || umount -l "$m"; done
}
trap unmount_work EXIT
unmount_work
if findmnt -rn -o TARGET | grep -q "^$WORK/"; then echo "Something is still open inside $WORK; restart the computer and try again."; exit 1; fi

echo "== 1/4 Debian $SUITE (arm64) with Unbrick's tools and Raspberry Pi's kernel"
rm -rf "$WORK"; mkdir -p "$WORK"
ROOT="$WORK/root"
mmdebstrap --mode=root --variant=minbase --architectures=arm64 --components="${COMP// /,}" "${KEYRING[@]}" \
  --include="$PKGS" \
  --setup-hook='mkdir -p "$1/etc/apt/preferences.d"' \
  --setup-hook="cp '$HERE/pi/apt-preferences' \"\$1/etc/apt/preferences.d/raspberrypi\"" \
  --aptopt='APT::Install-Recommends "false"' \
  --dpkgopt='path-exclude=/usr/share/man/*' \
  --dpkgopt='path-exclude=/usr/share/info/*' \
  --dpkgopt='path-exclude=/usr/share/doc/*' \
  --dpkgopt='path-include=/usr/share/doc/*/copyright' \
  --dpkgopt='path-exclude=/usr/share/locale/*' \
  --dpkgopt='path-include=/usr/share/locale/locale.alias' \
  --customize-hook="tar -C '$HERE/rootfs' --owner=root --group=root -cf - . | tar -C \"\$1\" -xf -" \
  --customize-hook="tar -C '$HERE/pi/rootfs' --owner=root --group=root -cf - . | tar -C \"\$1\" -xf -" \
  --customize-hook="install -D -m 644 '$WORK.lib/functions.sh' \"\$1/usr/local/lib/unbrick/functions.sh\"" \
  --customize-hook='chmod 755 "$1"/usr/local/sbin/unbrick-* "$1"/etc/initramfs-tools/scripts/init-top/unbrick-pi' \
  --customize-hook='rm -f "$1"/usr/local/sbin/unbrick-desktop "$1"/usr/local/sbin/unbrick-install' \
  --customize-hook='chroot "$1" systemctl enable unbrick.service' \
  --customize-hook='chroot "$1" systemctl mask apt-daily.timer apt-daily-upgrade.timer e2scrub_all.timer fstrim.timer' \
  --customize-hook='chroot "$1" passwd -l root >/dev/null' \
  --customize-hook='chroot "$1" update-initramfs -u -k all' \
  --customize-hook='chroot "$1" dpkg-query -W -f="\${Package} \${Version}\n" > "$1/usr/share/unbrick-packages.txt"' \
  --customize-hook='rm -rf "$1"/var/lib/apt/lists/* "$1"/var/cache/apt/*.bin "$1"/var/cache/apt/archives/*.deb "$1"/tmp/* "$1"/var/log/*.log; : > "$1/etc/machine-id"' \
  "$SUITE" "$ROOT" \
  "deb $MIRROR $SUITE $COMP" "deb $MIRROR $SUITE-updates $COMP" "deb $SECURITY $SUITE-security $COMP" \
  "deb [arch=arm64 signed-by=$HERE/pi/raspberrypi-archive.asc] $RPI $SUITE main"
unmount_work

echo "== 2/4 The Pi's start-up files"
K=$(ls "$ROOT"/boot/vmlinuz-*-rpi-v8 | sort -V | tail -1); V=${K##*/vmlinuz-}; I="$ROOT/boot/initrd.img-$V"
DTB="$ROOT/usr/lib/linux-image-$V"; FW="$ROOT/usr/lib/raspi-firmware"
[ -s "$K" ] && [ -s "$I" ] && [ -d "$DTB/broadcom" ] && [ -s "$FW/start4.elf" ] || { echo "The Pi's kernel, its start-up bundle or its firmware was not built."; exit 1; }
rm -rf "${OUT:?}/$LIVE"; mkdir -p "$OUT/$LIVE/overlays"
cp "$HERE/pi/config.txt" "$FW/start4.elf" "$FW/fixup4.dat" "$OUT/"
cp "$HERE/stick/unbrick/unbrick-stick.txt" "$OUT/unbrick/"
cp "$HERE/pi/cmdline.txt" "$FW/LICENCE.broadcom" "$OUT/$LIVE/"
cp "$K" "$OUT/$LIVE/kernel8.img"; cp "$I" "$OUT/$LIVE/initramfs8"
cp "$DTB"/broadcom/bcm2711-rpi-{4-b,400,cm4,cm4-io,cm4s}.dtb "$DTB"/broadcom/bcm2712*.dtb "$OUT/$LIVE/"
# Only the overlays a Pi loads by itself for these models or for the screen (380 more would only slow a phone's copy down).
# README must be there: without it the Pi looks for overlays at the top of the stick instead.
cp "$DTB"/overlays/{README,overlay_map.dtb,hat_map.dtb,bcm2712d0.dtbo,vc4-kms-v3d.dtbo,vc4-kms-v3d-pi4.dtbo,vc4-kms-v3d-pi5.dtbo} "$OUT/$LIVE/overlays/"

echo "== 3/4 Compressing the system (a few minutes)"
mksquashfs "$ROOT" "$OUT/$LIVE/filesystem.squashfs" -noappend -comp xz -b 1M \
  -wildcards -e 'boot/*' 'proc/*' 'sys/*' 'dev/*' 'run/*' 'tmp/*' 'usr/lib/linux-image-*' 'usr/lib/raspi-firmware' -no-progress 2>&1 >/dev/null | { grep -v 'Unrecognised xattr prefix' >&2 || true; }
[ -s "$OUT/$LIVE/filesystem.squashfs" ] || { echo "Compressing the system failed."; exit 1; }
echo "filesystem.squashfs" > "$OUT/$LIVE/filesystem.module"
{ echo "Unbrick rescue system for Raspberry Pi, Debian $SUITE arm64, built $(date -u +%Y-%m-%d)"; echo "kernel $V"; } > "$OUT/$LIVE/VERSION.txt"
cp "$ROOT/usr/share/unbrick-packages.txt" "$OUT/$LIVE/packages.txt"

echo "== 4/4 Checking it"
python3 "$HERE/pi/pack.py" check "$OUT"
echo "Rescue system for Raspberry Pi ready in $OUT: $(du -sh "$OUT" | cut -f1)."
