#!/bin/bash
# Build the "Use this computer anyway" desktop: an optional layer on top of the rescue system.
#
#   sudo rescue/build-desktop.sh [amd64|arm64] [OUT]      (run after build-rescue.sh; it calls this itself)
#
# Installs the desktop (desktop-packages.txt) into an overlay on top of the rescue system that build-rescue.sh
# left in $WORK/root, and compresses only what changed into OUT/unbrick/live*/desktop.squashfs. live-boot
# stacks it when GRUB starts with "module=desktop" (desktop.module lists both layers); the normal repair start
# reads filesystem.module and never sees it, so the rescue system stays small and fast.
# DESKTOP_OFFICE=0 leaves LibreOffice Writer out.
set -euo pipefail
ARCH=${1:-amd64}
OUT=$(mkdir -p "${2:-$PWD/rescue-out}" && cd "${2:-$PWD/rescue-out}" && pwd)
HERE=$(cd "$(dirname "$0")" && pwd)
WORK=${WORK:-/var/tmp/unbrick-rescue-$ARCH}
OFFICE=${DESKTOP_OFFICE:-1}
case $ARCH in
  amd64) LIVE=live;       BCJ=(-Xbcj x86);;
  arm64) LIVE=live-arm64; BCJ=();;
  *) echo "Architecture must be amd64 or arm64."; exit 1;;
esac
[ "$(id -u)" = 0 ] || { echo "Needs root: sudo $0 $*"; exit 1; }
BASE="$WORK/root"; [ -x "$BASE/usr/local/sbin/unbrick-start" ] || { echo "Build the rescue system first (build-rescue.sh)."; exit 1; }
D="$WORK/desktop"; U="$D/upper"; M="$D/merged"
cleanup() {
  local m; for m in $(findmnt -rn -o TARGET | grep "^$D/" | sort -r); do umount "$m" 2>/dev/null || umount -l "$m"; done
}
trap cleanup EXIT
cleanup; rm -rf "$D"; mkdir -p "$U" "$D/work" "$M"

PKGS=$(sed 's/#.*//' "$HERE/desktop-packages.txt" | awk -v a="[$ARCH]" -v o="$OFFICE" \
  'NF==1{print $1} NF==2 && $2==a{print $1} NF==2 && $2=="[office]" && o=="1"{print $1}')

echo "== desktop 1/3 installing the desktop on top of the rescue system"
if ! mount -t overlay overlay -o "lowerdir=$BASE,upperdir=$U,workdir=$D/work" "$M" 2>/dev/null; then
  # inside a container /var/tmp is itself an overlay, which can't hold another one: work in memory instead
  mount -t tmpfs -o size=8G tmpfs "$D"; mkdir -p "$U" "$D/work" "$M"
  mount -t overlay overlay -o "lowerdir=$BASE,upperdir=$U,workdir=$D/work" "$M"
fi
mount -t proc proc "$M/proc"; mount --rbind /sys "$M/sys"; mount --make-rslave "$M/sys"
mount --rbind /dev "$M/dev"; mount --make-rslave "$M/dev"; mount -t tmpfs tmpfs "$M/run"; mount -t tmpfs tmpfs "$M/tmp"
cp /etc/resolv.conf "$M/etc/resolv.conf" 2>/dev/null || true
printf '#!/bin/sh\nexit 101\n' > "$M/usr/sbin/policy-rc.d"; chmod 755 "$M/usr/sbin/policy-rc.d"   # start no services now
chroot "$M" env DEBIAN_FRONTEND=noninteractive apt-get update -qq
# shellcheck disable=SC2086
chroot "$M" env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
  -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold $PKGS >/dev/null

echo "== desktop 2/3 settings: big readable text, automatic sign-in, files kept on the stick"
tar -C "$HERE/desktop-rootfs" --owner=root --group=root -cf - . | tar -C "$M" -xf -
chmod 755 "$M"/usr/local/sbin/* "$M"/usr/local/bin/* 2>/dev/null || true
chmod 440 "$M/etc/sudoers.d/unbrick"
chroot "$M" sh -e -c '
  P=/etc/skel/.config/xfce4/xfconf/xfce-perchannel-xml; mkdir -p $P
  [ -f /etc/xdg/xfce4/panel/default.xml ] && cp /etc/xdg/xfce4/panel/default.xml $P/xfce4-panel.xml   # no "which panel?" question
  id unbrick >/dev/null 2>&1 || useradd -m -u 1000 -c "Unbrick" -s /bin/bash -G sudo,netdev,audio,video,plugdev,users unbrick
  passwd -d unbrick >/dev/null
  systemctl disable unbrick.service >/dev/null 2>&1 || true      # the repair screen: not in the desktop
  systemctl enable lightdm.service unbrick-desktop-home.service >/dev/null
  systemctl set-default graphical.target >/dev/null
  update-initramfs -u -k all >/dev/null 2>&1 || true
  dpkg-query -W -f="\${Package} \${Version}\n" > /usr/share/unbrick-desktop-packages.txt'
rm -f "$M/usr/sbin/policy-rc.d" "$M/etc/resolv.conf"
rm -rf "$M"/var/lib/apt/lists/* "$M"/var/cache/apt/*.bin "$M"/var/cache/apt/archives/*.deb "$M"/var/log/*.log "$M"/var/log/apt
: > "$M/etc/machine-id"
K=$(ls "$M"/boot/vmlinuz-* 2>/dev/null | sort -V | tail -1 || true)
I="$M/boot/initrd.img-${K##*/vmlinuz-}"
cleanup

echo "== desktop 3/3 compressing the desktop layer"
mkdir -p "$OUT/unbrick/$LIVE"
rm -f "$OUT/unbrick/$LIVE/desktop.squashfs"
# only the changes (overlayfs keeps deletions as 0/0 character devices, which live-boot's overlay understands)
mksquashfs "$U" "$OUT/unbrick/$LIVE/desktop.squashfs" -noappend -comp xz "${BCJ[@]}" -b 1M \
  -wildcards -e 'boot/*' 'proc/*' 'sys/*' 'dev/*' 'run/*' 'tmp/*' -no-progress 2>&1 >/dev/null | { grep -v 'Unrecognised xattr prefix' >&2 || true; }
echo "filesystem.squashfs" > "$OUT/unbrick/$LIVE/filesystem.module"
printf 'filesystem.squashfs\ndesktop.squashfs\n' > "$OUT/unbrick/$LIVE/desktop.module"
cp "$U/usr/share/unbrick-desktop-packages.txt" "$OUT/unbrick/$LIVE/desktop-packages.txt"
echo "Desktop layer ($ARCH, office=$OFFICE): $(du -h "$OUT/unbrick/$LIVE/desktop.squashfs" | cut -f1)"
