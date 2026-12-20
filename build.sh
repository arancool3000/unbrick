#!/bin/bash
# Build a repair-stick.   ./build.sh            download everything into ./downloads
#                         ./build.sh /dev/sdX   ...then WIPE /dev/sdX and build the stick (Linux, as root)
set -euo pipefail
cd "$(dirname "$0")"
VENTOY=1.1.19; CLAM=1.5.5; SYSRESC=13.04
DL=downloads; mkdir -p "$DL"
get() { [ -s "$DL/$(basename "$1")" ] || { echo "downloading $(basename "$1")"; curl -fL --retry 3 -o "$DL/$(basename "$1")" "$1"; }; }
get https://github.com/ventoy/Ventoy/releases/download/v$VENTOY/ventoy-$VENTOY-linux.tar.gz
get https://github.com/ventoy/Ventoy/releases/download/v$VENTOY/ventoy-$VENTOY-windows.zip
get https://github.com/Cisco-Talos/clamav/releases/download/clamav-$CLAM/clamav-$CLAM.win.x64.zip
get https://github.com/Cisco-Talos/clamav/releases/download/clamav-$CLAM/clamav-$CLAM.macos.universal.pkg
get https://www.cgsecurity.org/testdisk-7.2.win64.zip
get https://www.7-zip.org/a/7zr.exe
get https://fastly-cdn.system-rescue.org/releases/$SYSRESC/systemrescue-$SYSRESC-amd64.iso
get https://www.hirensbootcd.org/files/HBCD_PE_x64.iso
if command -v freshclam >/dev/null; then
  mkdir -p Tools/clamav-db
  printf 'DatabaseDirectory %s\nDatabaseMirror database.clamav.net\n' "$PWD/Tools/clamav-db" > "$DL/freshclam.conf"
  freshclam --config-file="$DL/freshclam.conf" || echo "virus definitions: update failed, try again later"
fi

DEV=${1:-}; [ -z "$DEV" ] && { echo "Downloads done. Run again with a device (e.g. ./build.sh /dev/sdb) to build the stick."; exit 0; }
[ "$(id -u)" = 0 ] || { echo "Building the stick needs root: sudo ./build.sh $DEV"; exit 1; }
[ -b "$DEV" ] || { echo "$DEV is not a disk"; exit 1; }
lsblk "$DEV"; read -r -p "EVERYTHING on $DEV will be erased. Type ERASE to continue: " ok; [ "$ok" = ERASE ] || exit 1

tar -xzf "$DL/ventoy-$VENTOY-linux.tar.gz" -C "$DL"
(cd "$DL/ventoy-$VENTOY" && echo y | ./Ventoy2Disk.sh -I "$DEV")
sleep 3; MNT=$(mktemp -d); mount "${DEV}1" "$MNT" 2>/dev/null || mount "${DEV}p1" "$MNT"
cp "$DL"/*.iso "$MNT/"
mkdir -p "$MNT/Tools/Windows/clamav" "$MNT/Tools/Windows/testdisk"
unzip -q -o "$DL/clamav-$CLAM.win.x64.zip" -d "$MNT/Tools/Windows/clamav-tmp" && mv "$MNT"/Tools/Windows/clamav-tmp/*/* "$MNT/Tools/Windows/clamav/" && rm -rf "$MNT/Tools/Windows/clamav-tmp"
unzip -q -o "$DL/testdisk-7.2.win64.zip" -d "$MNT/Tools/Windows/testdisk"
cp "$DL/7zr.exe" "$MNT/Tools/Windows/"
cp "$DL/clamav-$CLAM.macos.universal.pkg" "$MNT/Tools/Mac/" 2>/dev/null || { mkdir -p "$MNT/Tools/Mac"; cp "$DL/clamav-$CLAM.macos.universal.pkg" "$MNT/Tools/Mac/"; }
rsync -a --exclude downloads --exclude .git ./ "$MNT/"
sync; umount "$MNT"; echo "repair-stick built on $DEV"
