#!/bin/bash
# Build Unbrick's rescue system: the part of the drag-and-drop stick that a broken computer starts from.
#
#   sudo rescue/build-rescue.sh [amd64|arm64] [OUT]
#
# Needs a Debian 13 (or newer) computer or container with: mmdebstrap squashfs-tools dpkg-dev, run as root.
# (Building arm64 on an amd64 computer, or the other way round, also needs qemu-user-static or Rosetta.)
#
# Writes into OUT (default ./rescue-out), ready to be copied onto any FAT32 USB stick next to the Unbrick app:
#   EFI/BOOT/BOOTX64.EFI     Debian's shim, signed by Microsoft (both the 2011 and the 2023 UEFI CA)
#   EFI/BOOT/grubx64.efi     Debian's signed GRUB (its built-in start folder is EFI/debian)
#   EFI/BOOT/mmx64.efi       Debian's signed MOK manager (shim opens it if something needs approving)
#   EFI/debian/grub.cfg      the start menu: finds the stick by unbrick/unbrick-stick.txt, starts the repair
#   unbrick/live/            vmlinuz (Debian-signed kernel), initrd.img, filesystem.squashfs
#   unbrick/unbrick-stick.txt  the marker file
# arm64 uses BOOTAA64.EFI, grubaa64.efi, mmaa64.efi and unbrick/live-arm64/ instead; both fit on one stick.
#
# The steps are live-build's (Debian base system, live-boot, squashfs), written out with mmdebstrap so the
# layout is exactly what a plain FAT32 stick needs and the same script runs locally and in GitHub Actions.
set -euo pipefail
ARCH=${1:-amd64}
OUT=$(mkdir -p "${2:-$PWD/rescue-out}" && cd "${2:-$PWD/rescue-out}" && pwd)
HERE=$(cd "$(dirname "$0")" && pwd)
SUITE=${SUITE:-trixie}
MIRROR=${MIRROR:-http://deb.debian.org/debian}
SECURITY=${SECURITY:-http://security.debian.org/debian-security}
WORK=${WORK:-/var/tmp/unbrick-rescue-$ARCH}

case $ARCH in
  amd64) EFI=x64;  BOOTNAME=BOOTX64.EFI;  LIVE=live;       BCJ=(-Xbcj x86);;
  arm64) EFI=aa64; BOOTNAME=BOOTAA64.EFI; LIVE=live-arm64; BCJ=();;   # squashfs has no arm64 code filter
  *) echo "Architecture must be amd64 or arm64."; exit 1;;
esac
[ "$(id -u)" = 0 ] || { echo "Building the rescue system needs root: sudo $0 $*"; exit 1; }
for c in mmdebstrap mksquashfs dpkg-deb; do
  command -v "$c" >/dev/null || { echo "Missing $c. Install: apt-get install mmdebstrap squashfs-tools dpkg-dev"; exit 1; }
done

# the package list, for this architecture
PKGS=$(sed 's/#.*//' "$HERE/packages.txt" | awk -v a="[$ARCH]" 'NF==1{print $1} NF==2 && $2==a{print $1}' | paste -sd, -)
COMP="main contrib non-free-firmware"
KEYRING=(); [ -f /usr/share/keyrings/debian-archive-keyring.gpg ] && KEYRING=(--keyring=/usr/share/keyrings/debian-archive-keyring.gpg)

unmount_work() {   # mmdebstrap can leave /sys (with efivars inside it) mounted in the build root: never delete through it
  local m
  for m in $(findmnt -rn -o TARGET | grep "^$WORK/" | sort -r); do umount "$m" 2>/dev/null || umount -l "$m"; done
}
trap unmount_work EXIT
unmount_work
if findmnt -rn -o TARGET | grep -q "^$WORK/"; then echo "Something is still open inside $WORK; restart the computer and try again."; exit 1; fi

echo "== 1/4 Debian $SUITE ($ARCH) with Unbrick's tools"
rm -rf "$WORK"; mkdir -p "$WORK/debs"
ROOT="$WORK/root"
mmdebstrap --mode=root --variant=minbase --architectures="$ARCH" --components="${COMP// /,}" "${KEYRING[@]}" \
  --include="$PKGS" \
  --aptopt='APT::Install-Recommends "false"' \
  --dpkgopt='path-exclude=/usr/share/man/*' \
  --dpkgopt='path-exclude=/usr/share/info/*' \
  --dpkgopt='path-exclude=/usr/share/doc/*' \
  --dpkgopt='path-include=/usr/share/doc/*/copyright' \
  --dpkgopt='path-exclude=/usr/share/locale/*' \
  --dpkgopt='path-include=/usr/share/locale/locale.alias' \
  --customize-hook="tar -C '$HERE/rootfs' --owner=root --group=root -cf - . | tar -C \"\$1\" -xf -" \
  --customize-hook='chmod 755 "$1"/usr/local/sbin/unbrick-*' \
  --customize-hook='chroot "$1" systemctl enable unbrick.service' \
  --customize-hook='chroot "$1" systemctl mask clamav-freshclam.service apt-daily.timer apt-daily-upgrade.timer e2scrub_all.timer fstrim.timer' \
  --customize-hook='chroot "$1" passwd -l root >/dev/null' \
  --customize-hook='chroot "$1" update-initramfs -u -k all' \
  --customize-hook="chroot \"\$1\" sh -c 'cd /tmp && apt-get download shim-signed shim-helpers-$ARCH-signed grub-efi-$ARCH-signed $( [ "$ARCH" = amd64 ] && echo memtest86+ )' && mv \"\$1\"/tmp/*.deb '$WORK/debs/'" \
  --customize-hook='chroot "$1" dpkg-query -W -f="\${Package} \${Version}\n" > "$1/usr/share/unbrick-packages.txt"' \
  --customize-hook='rm -rf "$1"/var/lib/apt/lists/* "$1"/var/cache/apt/*.bin "$1"/var/cache/apt/archives/*.deb "$1"/tmp/* "$1"/var/log/*.log; : > "$1/etc/machine-id"' \
  "$SUITE" "$ROOT" \
  "deb $MIRROR $SUITE $COMP" "deb $MIRROR $SUITE-updates $COMP" "deb $SECURITY $SUITE-security $COMP"

unmount_work
echo "== 2/4 Start-up files (signed by Microsoft and Debian)"
X="$WORK/efi"; mkdir -p "$X"
for d in "$WORK"/debs/*.deb; do dpkg-deb -x "$d" "$X"; done
SHIM="$X/usr/lib/shim/shim$EFI.efi.signed"
MM="$X/usr/lib/shim/mm$EFI.efi.signed"
GRUB="$X/usr/lib/grub/$( [ "$ARCH" = amd64 ] && echo x86_64 || echo arm64 )-efi-signed/grub$EFI.efi.signed"
for f in "$SHIM" "$MM" "$GRUB"; do [ -s "$f" ] || { echo "A signed start-up file is missing from Debian's packages: $(basename "$f")"; exit 1; }; done
mkdir -p "$OUT/EFI/BOOT" "$OUT/EFI/debian" "$OUT/unbrick/$LIVE"
cp "$SHIM" "$OUT/EFI/BOOT/$BOOTNAME"
cp "$GRUB" "$OUT/EFI/BOOT/grub$EFI.efi"
cp "$MM"   "$OUT/EFI/BOOT/mm$EFI.efi"
cp "$HERE/grub.cfg" "$OUT/EFI/debian/grub.cfg"
cp "$HERE/stick/unbrick/unbrick-stick.txt" "$OUT/unbrick/"
# memory test (MemTest86+, GPLv2; PC only). It is not signed for Secure Boot: the menu says so.
MT=$(ls "$X"/boot/memtest86+x64.efi "$X"/boot/memtest86+*.efi 2>/dev/null | head -1 || true)   # none on arm64
if [ -n "$MT" ]; then mkdir -p "$OUT/EFI/unbrick"; cp "$MT" "$OUT/EFI/unbrick/memtest.efi"; fi

echo "== 3/4 Kernel and start-up memory disk"
K=$(ls "$ROOT"/boot/vmlinuz-* | sort -V | tail -1); I="$ROOT/boot/initrd.img-${K##*/vmlinuz-}"
[ -s "$K" ] && [ -s "$I" ] || { echo "The kernel or its start-up memory disk was not built."; exit 1; }
cp "$K" "$OUT/unbrick/$LIVE/vmlinuz"; cp "$I" "$OUT/unbrick/$LIVE/initrd.img"

echo "== 4/4 Compressing the system (a few minutes)"
rm -f "$OUT/unbrick/$LIVE/filesystem.squashfs"
mksquashfs "$ROOT" "$OUT/unbrick/$LIVE/filesystem.squashfs" -noappend -comp xz "${BCJ[@]}" -b 1M \
  -wildcards -e 'boot/*' 'proc/*' 'sys/*' 'dev/*' 'run/*' 'tmp/*' -no-progress 2>&1 >/dev/null | { grep -v 'Unrecognised xattr prefix' >&2 || true; }   # (ACLs are not needed)
[ -s "$OUT/unbrick/$LIVE/filesystem.squashfs" ] || { echo "Compressing the system failed."; exit 1; }

{ echo "Unbrick rescue system, Debian $SUITE $ARCH, built $(date -u +%Y-%m-%d)"
  echo "kernel $(basename "$K")"
  for d in "$WORK"/debs/*.deb; do echo "$(dpkg-deb -f "$d" Package) $(dpkg-deb -f "$d" Version)"; done
} > "$OUT/unbrick/$LIVE/VERSION.txt"
cp "$ROOT/usr/share/unbrick-packages.txt" "$OUT/unbrick/$LIVE/packages.txt"

# FAT32 cannot hold a file of 4 GB or more
big=$(find "$OUT" -type f -size +4194303k)
[ -z "$big" ] || { echo "Too big for a FAT32 stick: $big"; exit 1; }
# the optional "Use this computer anyway" desktop layer (desktop.squashfs); DESKTOP=0 leaves it out
if [ "${DESKTOP:-1}" = 1 ]; then WORK="$WORK" bash "$HERE/build-desktop.sh" "$ARCH" "$OUT"
else echo "filesystem.squashfs" > "$OUT/unbrick/$LIVE/filesystem.module"; fi
big=$(find "$OUT" -type f -size +4194303k); [ -z "$big" ] || { echo "Too big for a FAT32 stick: $big"; exit 1; }
echo "Rescue system ($ARCH) ready in $OUT: $(du -sh "$OUT/unbrick/$LIVE" | cut -f1) for the system, $(du -sh "$OUT/EFI" | cut -f1) for start-up."
