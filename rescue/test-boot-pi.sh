#!/bin/bash
# Start the Raspberry Pi rescue system in QEMU's Raspberry Pi 4 and let it repair a Pi that won't start.
# (Software emulation: about 25 minutes.)
#
#   sudo bash rescue/test-boot-pi.sh [PI_OUT]        PI_OUT is what build-rescue-pi.sh made
#   START=stick sudo -E bash rescue/test-boot-pi.sh  the other way round: Unbrick on a USB stick, the Pi's system on its card
#
# What it proves: a plain FAT32 card with the zip's files only copied on holds everything config.txt names; Raspberry Pi's
# kernel starts with it; the start-up bundle finds the live system; the first screen shows and waits; Check writes nothing
# to the Pi's own disk (compared byte for byte); Repair puts back a cut-short kernel, a missing board file and a wrong
# cmdline.txt; and the report is on the card.
# What it can't prove: a Pi's own start-up program (QEMU has none, so this script reads config.txt in its place), a Pi 5,
# 500 or 500+ (QEMU has no such machine), an SSD, a power supply, a real screen. Those need a real Pi.
# Needs: qemu-system-arm 9 or newer (-M raspi4b), squashfs-tools device-tree-compiler mtools dosfstools e2fsprogs python3.
set -u
HERE=$(cd "$(dirname "$0")" && pwd); REPO=$(cd "$HERE/.." && pwd)
PIOUT=$(cd "${1:-$PWD/rescue-pi-out}" && pwd) || exit 1
T=${T:-/var/tmp/unbrick-pi-boottest}; SHOTS=${SHOTS:-$T/screens}; START=${START:-card}
export MTOOLS_SKIP_CHECK=1 PYTHONDONTWRITEBYTECODE=1
PASS=0; FAIL=0
ok()  { echo "  PASS: $*"; PASS=$((PASS+1)); }
bad() { echo "  FAIL: $*"; FAIL=$((FAIL+1)); }
for c in qemu-system-aarch64 unsquashfs fdtoverlay mcopy mkfs.vfat mkfs.ext4 python3; do command -v $c >/dev/null || { echo "Missing $c. Install: apt-get install qemu-system-arm squashfs-tools device-tree-compiler mtools dosfstools e2fsprogs python3"; exit 1; }; done
qemu-system-aarch64 -M help | grep -q raspi4b || { echo "This QEMU has no raspi4b machine: version 9 or newer is needed."; exit 1; }
[ "$(id -u)" = 0 ] || { echo "Needs root, to unpack a whole Linux system with its owners."; exit 1; }
rm -rf "$T"; mkdir -p "$T/files" "$SHOTS"; cd "$T" || exit 1

cat > disk.py <<'EOF'
"""disk.py OUT ID part1.img:TYPE [part2.img:TYPE]: put partitions on a disk with a plain (MBR) table, padded to a power of two for QEMU's card slot"""
import os, struct, sys
out, ident, parts = sys.argv[1], int(sys.argv[2], 16), [p.split(":") for p in sys.argv[3:]]
m = bytearray(512); m[440:444] = struct.pack("<I", ident); m[510:] = b"\x55\xaa"; at = 2048
with open(out, "wb") as o:
    for i, (f, t) in enumerate(parts):
        n = os.path.getsize(f); m[446 + 16 * i:462 + 16 * i] = struct.pack("<B3sB3sII", 0, b"\xfe\xff\xff", int(t, 16), b"\xfe\xff\xff", at, n // 512); o.seek(at * 512)
        with open(f, "rb") as p:
            while (b := p.read(1 << 20)): o.write(b) if b.strip(b"\0") else o.seek(len(b), 1)
        at += (n // 512 + 2047) // 2048 * 2048
    o.seek(0); o.write(m); size = 1 << 28
    while size < at * 512: size *= 2
    o.truncate(size)
EOF
cat > screen.py <<'EOF'
"""screen.py FONT.psf SHOT.ppm: the text on a console screenshot, read by comparing every cell with the console's own font"""
import gzip, struct, sys
f = gzip.open(sys.argv[1]).read()
if f[:4] == b"\x72\xb5\x4a\x86": _, hdr, flags, n, size, h, w = struct.unpack("<7I", f[4:32]); w2 = True
else: hdr, n, size, h, w, flags, w2 = 4, 512 if f[2] & 1 else 256, f[3], f[3], 8, f[2] & 6, False
glyph, pos = {}, hdr + n * size
for i in range(n):
    if w2: e = f.index(b"\xff", pos); u = f[pos:e].split(b"\xfe")[0].decode("utf-8", "replace"); pos = e + 1
    else:
        u = ""
        while (c := struct.unpack("<H", f[pos:pos + 2])[0]) != 0xffff: u += chr(c) if c != 0xfffe else ""; pos += 2
        pos += 2
    a = [c for c in u if 32 <= ord(c) < 127]
    glyph.setdefault(f[hdr + i * size:hdr + (i + 1) * size], a[0] if a else (u[:1] or "?"))
d = open(sys.argv[2], "rb").read().split(b"\n", 3); W, H = map(int, d[1].split()); px = d[3]
for r in range(H // h):
    line = ""
    for c in range(W // w):
        cell = b""
        for y in range(h):
            o = ((r * h + y) * W + c * w) * 3; bits = 0
            for x in range(w): bits = bits << 1 | (max(px[o + x * 3:o + x * 3 + 3]) > 60)
            cell += (bits << (-w % 8)).to_bytes((w + 7) // 8, "big")
        line += " " if not any(cell) else glyph.get(cell, "?")
    print(line.rstrip())
EOF

echo "== the card: the zip's own files, copied onto plain FAT32"
python3 "$HERE/pi/pack.py" zip "$REPO" "$PIOUT" "$T/Unbrick-Pi.zip" || exit 1
python3 -c 'import sys, zipfile; z = zipfile.ZipFile("Unbrick-Pi.zip"); z.extractall("files"); print("  last file in the zip:", z.namelist()[-1])'
truncate -s 1500M p1.img; mkfs.vfat -F 32 -n "NO NAME" p1.img >/dev/null
mcopy -s -Q -i p1.img files/Unbrick-Pi/* ::/ || { echo "copying onto the FAT32 image failed"; exit 1; }
python3 disk.py card.img 11112222 p1.img:c; rm -rf p1.img files

echo "== what the Pi's own start-up program would load, read back from the card"
mtype -i card.img@@1M ::/config.txt > config.txt
eval "$(python3 - "$HERE/pi" <<'EOF'
import sys; sys.path.insert(0, sys.argv[1]); import pack
v, ini, ov = pack.settings(open("config.txt").read(), "pi4"); p = v["os_prefix"]
print(f'LOAD="{p}{v["kernel"]} {p}{ini[0]} {p}bcm2711-rpi-4-b.dtb {p}{v["cmdline"]}"; P5="{p}bcm2712-rpi-500.dtb"')
EOF
)"
i=0; for f in $LOAD $P5; do i=$((i+1)); if mcopy -n -i card.img@@1M "::/$f" boot$i 2>/dev/null && [ -s boot$i ]; then ok "on the card: $f"; else bad "$f is not on the card"; exit 1; fi; done
# The emulated Pi 4 has one USB port, which a real Pi 4 uses for power: switched on in this copy of the board description only.
cat > usb.dts <<'EOF'
/dts-v1/; /plugin/;
/ { compatible = "brcm,bcm2835"; fragment@0 { target = <&usb>; __overlay__ { compatible = "brcm,bcm2835-usb"; dr_mode = "host"; g-np-tx-fifo-size = <32>; g-rx-fifo-size = <558>; g-tx-fifo-size = <512 512 512 512 512 256 256>; status = "okay"; }; }; };
EOF
dtc -q -@ -I dts -O dtb usb.dts -o usb.dtbo && fdtoverlay -i boot3 -o board.dtb usb.dtbo || { echo "the board description could not be prepared"; exit 1; }

echo "== a Pi that won't start: power cut in the middle of an update"
SQ=$PIOUT/unbrick/live-pi; V=$(sed -n 's/^kernel //p' "$SQ/VERSION.txt")
unsquashfs -q -n -d root "$SQ/filesystem.squashfs" >/dev/null 2>&1; [ -d root/etc ] || { echo "the live system could not be unpacked"; exit 1; }
FONT=$T/font.psf.gz; cp root/usr/share/consolefonts/Lat15-TerminusBold16.psf.gz "$FONT"
mkdir -p root/boot/firmware root/usr/lib/linux-image-$V/broadcom fat
cp boot1 "root/boot/vmlinuz-$V"; cp boot2 "root/boot/initrd.img-$V"; cp "$SQ"/bcm27*.dtb "root/usr/lib/linux-image-$V/broadcom/"
printf 'PARTUUID=33334444-01 /boot/firmware vfat defaults 0 2\nPARTUUID=33334444-02 / ext4 defaults,noatime 0 1\n' > root/etc/fstab
echo raspberrypi > root/etc/hostname
cp boot1 fat/kernel8.img; cp boot2 fat/initramfs8; cp "$SQ"/bcm27*.dtb fat/; printf '[all]\nauto_initramfs=1\n' > fat/config.txt
truncate -s 4000000 fat/kernel8.img; rm fat/bcm2712-rpi-500.dtb
echo "console=tty1 root=PARTUUID=deadbeef-02 rootfstype=ext4 rootwait" > fat/cmdline.txt
truncate -s 256M p1.img; mkfs.vfat -F 32 -n bootfs p1.img >/dev/null; mcopy -i p1.img fat/* ::/
truncate -s 1700M p2.img; mkfs.ext4 -q -F -L rootfs -d root p2.img
python3 disk.py own.img 33334444 p1.img:c p2.img:83; rm -rf root fat p1.img p2.img
own_sum() { sha256sum < own.img; }
before=$(own_sum)

mon() { python3 - "$T/m.sock" "$1" <<'EOF'
import socket, sys, time
s = socket.socket(socket.AF_UNIX); s.settimeout(5)
try:
    s.connect(sys.argv[1]); time.sleep(0.2); s.recv(4096); s.sendall((sys.argv[2] + "\n").encode()); time.sleep(0.5); s.recv(4096)
except OSError: pass
EOF
}
start_pi() {
  local slot=card.img usb=own.img; [ "$START" = stick ] && { slot=own.img; usb=card.img; }
  rm -f m.sock
  nice qemu-system-aarch64 -M raspi4b -m 2G -smp 4 -accel tcg,thread=multi -kernel boot1 -initrd boot2 -dtb board.dtb -append "$(cat boot4)" \
    -drive if=sd,format=raw,file=$slot -drive if=none,id=usbdisk,format=raw,file=$usb \
    -device usb-hub,bus=usb-bus.0,port=1 -device usb-storage,bus=usb-bus.0,port=1.1,drive=usbdisk -device usb-kbd,bus=usb-bus.0,port=1.2 \
    -nic none -display none -serial null -monitor unix:m.sock,server,nowait 2>qemu.log &
  QPID=$!
}
stop_pi() { mon quit; sleep 1; kill $QPID 2>/dev/null; wait $QPID 2>/dev/null; }
see() { rm -f now.ppm; mon "screendump $T/now.ppm"; sleep 1; [ -s now.ppm ] && python3 screen.py "$FONT" now.ppm > now.txt; }
wait_for() {   # $1 text on the screen, $2 seconds, $3 name to keep the screen under
  local end=$((SECONDS + $2))
  while [ $SECONDS -lt $end ]; do
    kill -0 $QPID 2>/dev/null || return 2
    see; cp now.ppm "$SHOTS/$3.ppm" 2>/dev/null; cp now.txt "$SHOTS/$3.txt" 2>/dev/null
    grep -q -E "$1" now.txt 2>/dev/null && return 0
    sleep 10
  done
  return 1
}
gave_up() { bad "$1. The screen said:"; sed 's/^/      /' now.txt; stop_pi; echo "Pi start test: $PASS passed, $FAIL failed"; exit 1; }

echo "== start from the $START"
start_pi; t0=$SECONDS
wait_for 'Press a number' 1500 1-first || gave_up "the first screen did not appear"
ok "the first screen appears ($((SECONDS - t0)) s in emulation)"; sed 's/^/      /' now.txt
grep -q 'Nothing on it has been changed' now.txt && ok "it says nothing has been changed" || bad "it doesn't say nothing was changed"
grep -q "started from the Unbrick $([ "$START" = stick ] && echo USB stick || echo memory card)" now.txt && ok "it knows what it started from" || bad "wrong idea of what it started from"
grep -q 'Its own disk' now.txt && ok "it sees the Pi's own disk" || bad "it doesn't see the Pi's own disk"
sleep 45; see; grep -q 'Press a number' now.txt && ok "it waits for a choice" || bad "it went on by itself"
[ "$(own_sum)" = "$before" ] && ok "the Pi's own disk is byte for byte as it was" || bad "the Pi's own disk was changed before anyone chose anything"

echo "== 1, Check"
mon "sendkey 1"; wait_for 'Press any key to go back' 3000 2-check || gave_up "the check did not finish"
sed 's/^/      /' now.txt
grep -q 'can stop this Pi starting' now.txt && ok "the check finds that this Pi can't start" || bad "the check missed it"
[ "$(own_sum)" = "$before" ] && ok "the check changed nothing on the Pi's own disk" || bad "the check changed the Pi's own disk"

echo "== 2, Repair"
mon "sendkey ret"; wait_for 'Press a number' 120 3-menu || gave_up "the menu did not come back"
mon "sendkey 2"; wait_for 'Press any key to go back' 4500 4-repair || gave_up "the repair did not finish"
sed 's/^/      /' now.txt
grep -q 'start-up files are in order' now.txt && ok "the repair says the start-up files are in order" || bad "the repair did not finish the job"
mon "sendkey ret"; wait_for 'Press a number' 120 5-menu || gave_up "the menu did not come back"
grep -q 'Undo the last repair' now.txt && ok "the repair can be undone" || bad "no undo offered"
mcopy -n -i own.img@@1M ::/kernel8.img k; cmp -s k boot1 && ok "the kernel is whole again" || bad "the kernel is still damaged"
mcopy -n -i own.img@@1M ::/bcm2712-rpi-500.dtb d; cmp -s d boot5 && ok "the missing board file is back" || bad "the board file is still missing"
mtype -i own.img@@1M ::/cmdline.txt | grep -q 'root=PARTUUID=33334444-02' && ok "cmdline.txt points at the right partition" || bad "cmdline.txt is still wrong"

echo "== 0, Undo, then 9, Switch off"
mon "sendkey 0"; wait_for 'Press Y to do it' 60 6-undo && mon "sendkey y"; wait_for 'Press any key to go back' 300 7-undone || gave_up "the undo did not finish"
sed 's/^/      /' now.txt
[ "$(mcopy -n -i own.img@@1M ::/kernel8.img - | wc -c)" = 4000000 ] && mtype -i own.img@@1M ::/cmdline.txt | grep -q 'deadbeef-02' && ok "undo puts back exactly what was there" || bad "undo did not put the old files back"
mon "sendkey ret"; wait_for 'Press a number' 120 8-menu || gave_up "the menu did not come back"
mon "sendkey 9"; end=$((SECONDS + 240)); while [ $SECONDS -lt $end ] && kill -0 $QPID 2>/dev/null; do sleep 3; done
kill -0 $QPID 2>/dev/null && { echo "  (the emulator does not switch off by itself)"; stop_pi; }

rep=$(mdir -b -i card.img@@1M ::/Reports 2>/dev/null | grep 'offline-repair-.*\.txt$' | tail -1)
[ -n "$rep" ] && mtype -i card.img@@1M "$rep" > "$SHOTS/report.txt" && grep -q 'FIXED put back' "$SHOTS/report.txt" && ok "the report on the card says what was put back" || bad "no complete report on the card"
echo; echo "Screens: $SHOTS"; echo "Pi start test: $PASS passed, $FAIL failed"; [ $FAIL = 0 ]
