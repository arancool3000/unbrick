#!/bin/bash
# Build Unbrick's own tiny rescue system from Debian's packages (no Debian live, no installer).
#
#   sudo rescue-tiny/build-tiny.sh amd64|arm64 [OUT]        default OUT: rescue-tiny-out
#
# Runs on Debian or Ubuntu (a container, a VM or a PC). It needs: apt, dpkg-deb, cpio, gzip, xz-utils,
# squashfs-tools, kmod (depmod) and the Debian archive keyring. It builds for amd64 or arm64 from either kind
# of machine: nothing is run inside the new system while it is built, files are only unpacked and copied.
#
# What it makes (copy OUT/unbrick onto the stick next to the rest of Unbrick):
#   unbrick/tiny/vmlinuz-ARCH          Debian's kernel, exactly as Debian signed it (Secure Boot keeps working)
#   unbrick/tiny/initrd-ARCH.img       our first stage: busybox + our /init + the drivers needed to find the stick
#   unbrick/tiny/tools-ARCH.squashfs   the tools system: busybox, bash, disk repair tools, Python, the menu
#   unbrick/tiny/grub-tiny.cfg         GRUB menu entries that start it (see README.md, "Boot stages")
# Every step says what it does in one line; the details go to OUT/build-tiny-ARCH.log.
set -eu
ARCH=${1:-}; OUT=${2:-rescue-tiny-out}
case $ARCH in amd64|arm64) ;; *) echo "Usage: $0 amd64|arm64 [OUT]"; exit 2 ;; esac
[ "$(id -u)" = 0 ] || { echo "Run it as root (sudo): the files in the system must belong to root."; exit 2; }
HERE=$(cd "$(dirname "$0")" && pwd)
SUITE=${SUITE:-trixie}; MIRROR=${MIRROR:-http://deb.debian.org/debian}
KEYRING=${KEYRING:-/usr/share/keyrings/debian-archive-keyring.gpg}
mkdir -p "$OUT"; OUT=$(cd "$OUT" && pwd)
# work on a local Linux disk: shared folders often refuse root-owned files
W=${WORK:-/var/tmp/unbrick-tiny-$ARCH}; LOG=$OUT/build-tiny-$ARCH.log
rm -rf "$W"; mkdir -p "$W"; : > "$LOG"
step() { echo "== $*"; echo "== $*" >> "$LOG"; }
die()  { echo "STOPPED: $*"; echo "(details: $LOG)"; exit 1; }
for c in apt-get dpkg-deb cpio gzip xz mksquashfs depmod; do command -v $c >/dev/null || die "the build needs '$c' (apt-get install apt dpkg cpio gzip xz-utils squashfs-tools kmod)"; done
[ -f "$KEYRING" ] || die "no Debian archive keyring at $KEYRING (apt-get install debian-archive-keyring)"

step "1/6 packages: ask Debian ($SUITE, $ARCH) for the kernel and the tools, with every library they need"
# A private apt with an EMPTY list of installed packages: apt then fetches every dependency, and nothing of
# the build machine (which may be Ubuntu, or another architecture) leaks in.
A=$W/apt; mkdir -p "$A/lists/partial" "$A/cache/archives/partial" "$A/etc/apt.conf.d" "$A/etc/preferences.d"; : > "$A/status"
echo "deb [signed-by=$KEYRING] $MIRROR $SUITE main" > "$A/etc/sources.list"
APT=(-o Dir::State="$A" -o Dir::State::status="$A/status" -o Dir::Cache="$A/cache" -o Dir::Etc="$A/etc"
     -o Dir::Etc::SourceList="$A/etc/sources.list" -o Dir::Etc::SourceParts=/nonexistent -o Dir::Etc::Parts="$A/etc/apt.conf.d"
     -o Dir::Etc::PreferencesParts="$A/etc/preferences.d" -o APT::Architecture="$ARCH" -o APT::Architectures::="$ARCH"
     -o Debug::NoLocking=1 -o APT::Install-Recommends=0 -o Acquire::Languages=none -o APT::Sandbox::User=root)
PKGS=$(sed 's/#.*//' "$HERE/packages-tiny.txt" | tr -s ' \n' ' ')
apt-get "${APT[@]}" update >> "$LOG" 2>&1 || die "could not read Debian's package lists (internet? mirror $MIRROR?)"
apt-get "${APT[@]}" install -y --download-only $PKGS "linux-image-$ARCH" >> "$LOG" 2>&1 || die "Debian could not supply every package (see the log)"
DEBS=$A/cache/archives; echo "   $(ls "$DEBS"/*.deb | wc -l) packages, $(du -sm "$DEBS" | cut -f1) MB downloaded"

step "2/6 kernel: unpack Debian's signed kernel and its drivers"
K=$W/kernel; mkdir -p "$K"
for d in "$DEBS"/linux-image-*.deb; do dpkg-deb -x "$d" "$K"; done
VMLINUZ=$(ls "$K"/boot/vmlinuz-* | head -1); [ -f "$VMLINUZ" ] || die "the kernel package had no vmlinuz"
KVER=${VMLINUZ##*/vmlinuz-}; MODS=$K/usr/lib/modules/$KVER; [ -d "$MODS" ] || MODS=$K/lib/modules/$KVER
# Debian packs drivers with xz; busybox's insmod wants them plain. Unpacking keeps Debian's signature on each
# driver (it sits at the end of the plain file), so Secure Boot's driver check still passes.
find "$MODS" -name '*.ko.xz' -exec xz -d {} + ; find "$MODS" -name '*.ko.zst' -exec sh -c 'for f; do zstd -qd --rm "$f"; done' _ {} +
depmod -b "$K/usr" "$KVER" 2>>"$LOG" || depmod -b "$K" "$KVER" >> "$LOG" 2>&1
echo "   kernel $KVER"

step "3/6 first stage (initrd): busybox + our /init + only the drivers needed to find the stick"
I=$W/initrd; mkdir -p "$I/bin" "$I/etc" "$I/lib/modules" "$I/dev" "$I/proc" "$I/sys"
BB=$W/bb; mkdir -p "$BB"; dpkg-deb -x "$DEBS"/busybox-static_*.deb "$BB"
cp "$BB/usr/bin/busybox" "$I/bin/busybox" 2>/dev/null || cp "$BB/bin/busybox" "$I/bin/busybox"
ln -s busybox "$I/bin/sh"
install -m 755 "$HERE/files/init" "$I/init"
echo "$ARCH" > "$I/etc/unbrick-arch"; echo "$KVER" > "$I/etc/unbrick-kernel"
# modules.dep lists, for each driver, every driver it needs; load those first (the list is written that way)
want=$(sed 's/#.*//' "$HERE/modules-initrd.txt" | tr -s ' \n' ' ' | tr - _)
awk -v want=" $want " '
  function base(p,  b) { b=p; sub(/.*\//,"",b); sub(/\.ko.*/,"",b); gsub(/-/,"_",b); return b }
  { sub(/:$/,"",$1); dep[base($1)]=$0; path[base($1)]=$1 }
  END { n=split(want,w," "); for(i=1;i<=n;i++) if (w[i] in dep) { m=split(dep[w[i]],f," ");
          for(j=m;j>=2;j--) if(!(f[j] in seen)){seen[f[j]]=1; print f[j]}
          p=path[w[i]]; if(!(p in seen)){seen[p]=1; print p} } }' "$MODS/modules.dep" > "$I/etc/unbrick-modules"
while read -r m; do mkdir -p "$I/lib/modules/$(dirname "$m")"; cp "$MODS/$m" "$I/lib/modules/$m"; done < "$I/etc/unbrick-modules"
echo "   $(wc -l < "$I/etc/unbrick-modules") drivers (the rest are built into Debian's kernel)"
mkdir -p "$OUT/unbrick/tiny"
(cd "$I" && find . | LC_ALL=C sort | cpio -o -H newc -R 0:0 --quiet | gzip -9n) > "$OUT/unbrick/tiny/initrd-$ARCH.img"
cp "$VMLINUZ" "$OUT/unbrick/tiny/vmlinuz-$ARCH"

step "4/6 tools system: unpack the tools and their libraries (documentation and translations left out)"
R=$W/root; mkdir -p "$R/usr/bin" "$R/usr/sbin" "$R/usr/lib"
ln -s usr/bin "$R/bin"; ln -s usr/sbin "$R/sbin"; ln -s usr/lib "$R/lib"
[ "$ARCH" = amd64 ] && { mkdir -p "$R/usr/lib64"; ln -s usr/lib64 "$R/lib64"; }
SKIP='^(linux-image-|debconf|perl-base|dpkg|base-files|base-passwd|init-system-helpers|debianutils|usr-is-merged|libc-bin|libdebconfclient)'
for d in "$DEBS"/*.deb; do
  n=${d##*/}; n=${n%%_*}
  echo "$n" | grep -Eq "$SKIP" && continue
  dpkg-deb --fsys-tarfile "$d" | tar -x --keep-directory-symlink --exclude=./usr/share/doc --exclude=./usr/share/man --exclude=./usr/share/locale --exclude=./usr/share/info -C "$R" || die "could not unpack $n"
  echo "$n" >> "$W/in-tools.txt"
done
rm -rf "$R"/usr/share/{doc,man,info,locale,lintian,bash-completion,bug,menu} "$R"/etc/{cron.*,logrotate.d,init.d}
# drivers for the tools system: everything that helps repair (disks, USB, network cables, file systems),
# not graphics, sound, Wi-Fi or TV cards (those need big firmware files a rescue does not need)
mkdir -p "$R/usr/lib/modules"; cp -a "$MODS" "$R/usr/lib/modules/"
TM=$R/usr/lib/modules/$KVER/kernel
rm -rf "$TM"/sound "$TM"/drivers/{gpu,media,staging,infiniband,iio,isdn,net/wireless,bluetooth,comedi,video/fbdev,net/can,mtd,thunderbolt,hwmon,input/touchscreen}
depmod -b "$R/usr" "$KVER" >> "$LOG" 2>&1 || true
echo "   $(wc -l < "$W/in-tools.txt") packages unpacked"

step "5/6 our files: start-up (busybox init), the menu, accounts, network by cable"
ln -sf /usr/bin/busybox "$R/usr/sbin/init"
[ -e "$R/usr/bin/sh" ] || ln -s busybox "$R/usr/bin/sh"   # Debian's sh (dash) is left out; busybox's sh does the job
install -m 644 "$HERE/files/inittab" "$R/etc/inittab"
install -m 755 "$HERE/files/rc.tiny" "$R/etc/rc.tiny"
install -m 755 "$HERE/files/unbrick-tiny-menu" "$R/usr/sbin/unbrick-tiny-menu"
mkdir -p "$R/usr/share/udhcpc" "$R/root" "$R/tmp" "$R/run" "$R/proc" "$R/sys" "$R/dev" "$R/mnt/stick" "$R/var/log"
install -m 755 "$HERE/files/udhcpc.script" "$R/usr/share/udhcpc/default.script"
echo 'root:x:0:0:root:/root:/bin/bash' > "$R/etc/passwd"; echo 'root:x:0:' > "$R/etc/group"; echo 'root::0::::::' > "$R/etc/shadow"; chmod 600 "$R/etc/shadow"
printf 'export PATH=/usr/sbin:/usr/bin:/sbin:/bin\nexport TERM=${TERM:-linux}\nPS1="unbrick# "\n' > "$R/etc/profile"
echo unbrick > "$R/etc/hostname"; ln -sf /proc/mounts "$R/etc/mtab"
printf 'PRETTY_NAME="Unbrick tiny rescue system (%s, Debian %s packages)"\nID=unbrick-tiny\n' "$ARCH" "$SUITE" > "$R/etc/os-release"
echo "$KVER" > "$R/etc/unbrick-kernel"; cp "$W/in-tools.txt" "$R/etc/unbrick-packages"
rm -f "$OUT/unbrick/tiny/tools-$ARCH.squashfs"
mksquashfs "$R" "$OUT/unbrick/tiny/tools-$ARCH.squashfs" -comp xz -noappend -all-root -quiet >> "$LOG" 2>&1 || die "could not pack the tools file"

step "6/6 start menu entries for GRUB, and the sizes"
sed "s/@ARCH@/$ARCH/g" "$HERE/files/grub-tiny.cfg" > "$OUT/unbrick/tiny/grub-tiny-$ARCH.cfg"
T=0; for f in "$OUT"/unbrick/tiny/*-"$ARCH"*; do s=$(du -k "$f" | cut -f1); T=$((T+s)); printf '   %-26s %6d KB\n' "${f##*/}" "$s"; done
echo "   total for $ARCH: $((T/1024)) MB (target: under 150 MB)"
{ echo "built $(date -u +%F) suite=$SUITE arch=$ARCH kernel=$KVER"; cat "$W/in-tools.txt"; } > "$OUT/unbrick/tiny/BUILD-INFO-$ARCH.txt"
[ "${KEEP_WORK:-}" = 1 ] || rm -rf "$W"
echo "Done: $OUT/unbrick/tiny"
