#!/bin/bash
# Test the "Use this computer anyway" desktop and its installer (arm64, QEMU "virt" + virtio-gpu, UEFI).
#
#   sudo bash rescue/test-desktop.sh RESCUE_OUT [SCANANDFIX_DIR]      (on a Debian/Ubuntu arm64 computer or VM)
#
# 1. a FAT32 "stick" with the rescue system and unbrick/start-desktop.txt: GRUB must start the desktop by
#    itself; screenshot after it is up (desktop-live.png).
# 2. the installer writes the desktop onto a 16 GB loop-device "memory card" (unbrick-install --card), then
#    that card alone is started in QEMU; screenshot (desktop-card.png).
# Needs: qemu-system-arm qemu-efi-aarch64 mtools dosfstools socat python3.
set -u
RESCUE=$(cd "$1" && pwd); SAF=${2:-}
HERE=$(cd "$(dirname "$0")" && pwd)
T=${T:-/var/tmp/unbrick-desktoptest}; SHOTS=${SHOTS:-$T/shots}
WAIT_LIVE=${WAIT_LIVE:-420}; WAIT_CARD=${WAIT_CARD:-360}
FW=/usr/share/AAVMF/AAVMF_CODE.no-secboot.fd; [ -f "$FW" ] || FW=/usr/share/AAVMF/AAVMF_CODE.fd
mkdir -p "$T" "$SHOTS"; cd "$T" || exit 1
ACC=(-accel tcg,thread=multi -cpu max); [ -e /dev/kvm ] && ACC=(-accel kvm -cpu host)

run_qemu() {   # $1 name, $2 disk image, $3 seconds to wait before the screenshot
  local n=$1 img=$2 w=$3
  cp /usr/share/AAVMF/AAVMF_VARS.fd "vars-$n.fd"
  rm -f "mon-$n"
  qemu-system-aarch64 -M virt "${ACC[@]}" -smp 4 -m 3072 \
    -drive if=pflash,format=raw,readonly=on,file="$FW" -drive if=pflash,format=raw,file="vars-$n.fd" \
    -device virtio-gpu-pci,xres=1280,yres=800 -device qemu-xhci -device usb-kbd -device usb-tablet \
    -drive if=none,id=d0,format=raw,file="$img" -device usb-storage,drive=d0,removable=on \
    -netdev user,id=n0 -device virtio-net-pci,netdev=n0 \
    -display none -serial file:"serial-$n.log" -monitor unix:"mon-$n",server,nowait &
  local pid=$!
  sleep "$w"
  echo "sendkey ctrl" | socat - UNIX-CONNECT:"mon-$n" >/dev/null 2>&1; sleep 5   # wake the screen if it blanked
  echo "screendump $T/$n.ppm" | socat - UNIX-CONNECT:"mon-$n" >/dev/null 2>&1 || \
    python3 -c "import socket,sys;s=socket.socket(socket.AF_UNIX);s.connect('mon-$n');s.send(b'screendump $T/$n.ppm\n');import time;time.sleep(3)"
  sleep 3
  python3 - "$n.ppm" "$SHOTS/$n.png" <<'PY' && echo "  screenshot: $SHOTS/$n.png"
import sys, zlib, struct
d = open(sys.argv[1], 'rb').read(); p = d.split(maxsplit=3); w, h = int(p[1]), int(p[2]); px = p[3][4:]   # after '255' + one space
raw = b''.join(b'\0' + px[y*w*3:(y+1)*w*3] for y in range(h))
ch = lambda t, b: struct.pack('>I', len(b)) + t + b + struct.pack('>I', zlib.crc32(t + b))
open(sys.argv[2], 'wb').write(b'\x89PNG\r\n\x1a\n' + ch(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)) + ch(b'IDAT', zlib.compress(raw)) + ch(b'IEND', b''))
PY
  kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null
}

echo "== 1. the stick, set to start the desktop"
S=$T/stick; rm -rf "$S"; mkdir -p "$S"; cp -r "$RESCUE"/. "$S"/
[ -n "$SAF" ] && cp -r "$SAF" "$S/ScanAndFix"
echo test > "$S/unbrick/start-desktop.txt"
MB=$(( $(du -sm "$S" | cut -f1) + 1200 ))   # room for the saved-files image
rm -f part.img stick.img; truncate -s ${MB}M part.img; mkfs.vfat -F 32 -n "PHONE USB" part.img >/dev/null
MTOOLS_SKIP_CHECK=1 mcopy -s -Q -i part.img "$S"/* ::/ || exit 1
truncate -s 1M stick.img; cat part.img >> stick.img; rm -f part.img
printf 'label: dos\nstart=2048, type=c\n' | sfdisk -q --wipe never stick.img
run_qemu desktop-live stick.img "$WAIT_LIVE"
grep -a "saved files\|Started lightdm\|making room" serial-desktop-live.log | head -5

echo "== 2. install onto a 16 GB 'memory card' (loop device)"
rm -f card.img; truncate -s 16G card.img
LD=$(losetup -fP --show card.img)
mkdir -p "$T/medium/unbrick"; mount -t vfat -o ro,offset=1048576 stick.img "$T/medium" || exit 1
UNBRICK_MEDIUM=$T/medium bash "$HERE/rootfs/usr/local/sbin/unbrick-install" --target "$LD" --card --yes-erase </dev/null 2>&1 | tr '\r' '\n' | grep -v '^ *[0-9,]* *[0-9]*%' | tail -40
rc=${PIPESTATUS[0]}; umount "$T/medium"; losetup -d "$LD"
echo "  installer exit: $rc"
[ "$rc" = 0 ] || exit 1
run_qemu desktop-card card.img "$WAIT_CARD"
