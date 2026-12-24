#!/bin/bash
# Real tests for the gadgets fixer, inside a Linux VM, as root:
#   limactl shell <vm> -- sudo bash .../ScanAndFix/fixers/gadgets/tests/vm-test.sh <writable work folder with media/ from make-media.sh>
# Builds card images laid out like each device's card (Switch, GoPro, DJI, dash cam, camera, 3D printer, Klipper Pi,
# Steam Deck), damages them in realistic ways, runs the fixer, checks the repair, then checks undo restores every byte.
set -u
HERE="$(cd "$(dirname "$0")/.." && pwd)"
W="${1:?work folder}"; MEDIA="$W/media"
T=/tmp/gadgets-vm; rm -rf "$T" "$W/rec"; mkdir -p "$T"
export UNBRICK_STICK="$W/stick" PYTHONDONTWRITEBYTECODE=1 UNBRICK_TEST_LOOP=1
rm -rf "$UNBRICK_STICK"; mkdir -p "$UNBRICK_STICK/ScanAndFix"
G() { python3 -I "$HERE/gadgets.py" "$@"; }
PASS=0; FAIL=0
ok()  { echo "PASS: $1"; PASS=$((PASS+1)); }
bad() { echo "FAIL: $1"; FAIL=$((FAIL+1)); }
expect() { if grep -q -E -- "$2" "$3"; then ok "$1"; else bad "$1 (wanted: $2)"; sed 's/^/      | /' "$3" | tail -25; fi; }
refuse() { if grep -q -E -- "$2" "$3"; then bad "$1 (unwanted: $2)"; sed 's/^/      | /' "$3" | tail -25; else ok "$1"; fi; }
noleak() { if grep -q -E "Traceback|Error:|errno|Exception" "$2"; then bad "$1 leaked a raw error"; grep -E "Traceback|Error:|errno|Exception" "$2" | head -3; else ok "$1: no raw errors"; fi; }
img() { truncate -s "$2" "$T/$1.img"; losetup -f --show "$T/$1.img"; }
attr_of() { python3 -I -c "
import sys; sys.path.insert(0,'$HERE'); import fatfs
r=fatfs.Raw(sys.argv[1]); v=fatfs.Volume(r); e=v.find(sys.argv[2]); print(hex(e.attr) if e else 'none')" "$1" "$2"; }
cleanup() { umount -q /mnt/g* 2>/dev/null; for l in $(losetup -j "$T" -O NAME -n 2>/dev/null; losetup -a | grep "$T" | cut -d: -f1); do losetup -d "$l" 2>/dev/null; done; }
trap cleanup EXIT

echo "=== 1. Nintendo Switch card, FAT32, copied on a Mac (no archive flags, ._ files)"
L=$(img switch32 96M); mkfs.fat -F 32 -n SWITCH "$L" >/dev/null
mkdir -p /mnt/gsw; mount "$L" /mnt/gsw
mkdir -p /mnt/gsw/Nintendo/Contents/registered/000000000000000000000000000000AB/aaaa.nca /mnt/gsw/Nintendo/Contents/registered/000000000000000000000000000000AC \
         /mnt/gsw/Nintendo/Album/2024/01/01 /mnt/gsw/Nintendo/save
head -c 300000 /dev/urandom > /mnt/gsw/Nintendo/Contents/registered/000000000000000000000000000000AB/aaaa.nca/00
head -c 100000 /dev/urandom > /mnt/gsw/Nintendo/Contents/registered/000000000000000000000000000000AB/aaaa.nca/01
head -c 5000 /dev/urandom > /mnt/gsw/Nintendo/Contents/registered/000000000000000000000000000000AC/small.nca
cp "$MEDIA/good.jpg" /mnt/gsw/Nintendo/Album/2024/01/01/2024010112000000-ABCDEF.jpg
head -c 4096 /dev/urandom > /mnt/gsw/Nintendo/save/8000000000000000
printf 'Mac' > /mnt/gsw/Nintendo/Contents/registered/000000000000000000000000000000AB/aaaa.nca/._00
printf 'Mac' > /mnt/gsw/.DS_Store; printf 'Mac' > /mnt/gsw/Nintendo/._save
mkdir -p /mnt/gsw/.Spotlight-V100; printf x > /mnt/gsw/._Nintendo
echo "  archive flag before: $(umount /mnt/gsw; attr_of $L Nintendo/Contents/registered/000000000000000000000000000000AB/aaaa.nca; mount $L /mnt/gsw)"
MODE=scan G detect --device "$L" > "$T/o" 2>&1; expect "Switch card recognised by layout" "GADGET: switch" "$T/o"
MODE=scan G switch --device "$L" > "$T/o" 2>&1
expect "scan mode finds the lost archive flag" "lost their 'archive' flag" "$T/o"
expect "scan mode finds Mac helper files" "hidden Mac helper file" "$T/o"; refuse "scan mode changes nothing" "FIXED" "$T/o"
MODE=auto G switch --device "$L" > "$T/o" 2>&1; cat "$T/o" | sed 's/^/      > /'
expect "auto: Mac helper files moved to quarantine" "FIXED moved 4 Mac helper" "$T/o"
expect "auto: archive flag set and verified" "FIXED set the archive flag on 1 Switch folder.*verified" "$T/o"
noleak "switch fat32" "$T/o"
mountpoint -q /mnt/gsw && ok "card mounted again afterwards" || bad "card not remounted"
[ ! -e /mnt/gsw/Nintendo/._save ] && ok "._save gone from card" || bad "._save still on card"
umount /mnt/gsw
A=$(attr_of $L Nintendo/Contents/registered/000000000000000000000000000000AB/aaaa.nca); [ "$A" = 0x30 ] && ok "aaaa.nca is now dir+archive (0x30)" || bad "aaaa.nca attr $A"
A=$(attr_of $L Nintendo/Album); [ "$A" = 0x10 ] && ok "ordinary folders left alone" || bad "Album attr $A"
fsck.fat -n "$L" >/dev/null 2>&1 && ok "fsck.fat: card clean after fix" || bad "fsck.fat unhappy after fix"
mount "$L" /mnt/gsw
G undo > "$T/o" 2>&1; expect "undo runs" "FIXED every change" "$T/o"; noleak "undo" "$T/o"
[ -e /mnt/gsw/Nintendo/._save ] && ok "undo put ._save back" || bad "._save not restored"
umount /mnt/gsw
A=$(attr_of $L Nintendo/Contents/registered/000000000000000000000000000000AB/aaaa.nca); [ "$A" = 0x10 ] && ok "undo cleared the archive flag again" || bad "after undo attr $A"

echo "=== 2. Nintendo Switch card, exFAT (entry-set checksum must stay valid)"
L=$(img switchx 128M); mkfs.exfat -L SWITCHX "$L" >/dev/null
mkdir -p /mnt/gsx; mount "$L" /mnt/gsx
mkdir -p /mnt/gsx/Nintendo/Contents/registered/00000000000000000000000000000001/bbbb.nca /mnt/gsx/Nintendo/save
head -c 200000 /dev/urandom > /mnt/gsx/Nintendo/Contents/registered/00000000000000000000000000000001/bbbb.nca/00
head -c 200 /dev/urandom > /mnt/gsx/Nintendo/save/x
umount /mnt/gsx
IMGSHA=$(sha256sum "$T/switchx.img" | cut -c1-64)
MODE=auto G switch --device "$L" > "$T/o" 2>&1
expect "exFAT: archive flag set" "FIXED set the archive flag on 1" "$T/o"; noleak "switch exfat" "$T/o"
A=$(attr_of $L Nintendo/Contents/registered/00000000000000000000000000000001/bbbb.nca); [ "$A" = 0x30 ] && ok "bbbb.nca dir+archive" || bad "exfat attr $A"
fsck.exfat -n "$L" > "$T/f" 2>&1 && ok "fsck.exfat: entry-set checksum valid after edit" || { bad "fsck.exfat unhappy"; cat "$T/f"; }
G undo > "$T/o" 2>&1
[ "$(sha256sum "$T/switchx.img" | cut -c1-64)" = "$IMGSHA" ] && ok "undo restored the exFAT card byte for byte" || bad "exFAT image differs after undo"

echo "=== 3. GoPro card, FAT32, removed while recording (dirty, lost clusters, wrong free count, cut video)"
L=$(img gopro 96M); mkfs.fat -F 32 -n GOPRO "$L" >/dev/null
mkdir -p /mnt/ggp; mount "$L" /mnt/ggp; mkdir -p /mnt/ggp/DCIM/100GOPRO /mnt/ggp/MISC
cp "$MEDIA/good.mp4" /mnt/ggp/DCIM/100GOPRO/GX010001.MP4; cp "$MEDIA/cut.mp4" /mnt/ggp/DCIM/100GOPRO/GX010002.MP4
cp "$MEDIA/low.mp4" /mnt/ggp/DCIM/100GOPRO/GL010002.LRV; cp "$MEDIA/empty.mp4" /mnt/ggp/DCIM/100GOPRO/GX010003.MP4
cp "$MEDIA/good.jpg" /mnt/ggp/DCIM/100GOPRO/GOPR0004.JPG; cp "$MEDIA/cut.jpg" /mnt/ggp/DCIM/100GOPRO/GOPR0005.JPG
echo '{"camera type":"HERO9 Black"}' > /mnt/ggp/MISC/version.txt
umount /mnt/ggp
python3 - "$T/gopro.img" <<'PY'
import struct,sys
p=sys.argv[1]; f=open(p,'r+b'); b=bytearray(f.read(512))
rsvd=struct.unpack_from('<H',b,14)[0]; fatsz=struct.unpack_from('<I',b,36)[0]; nf=b[16]
b[65]|=1; f.seek(0); f.write(b)                                   # dirty: not ejected
f.seek(512+488); f.write(struct.pack('<I',12345))                   # wrong free-cluster count
for k in range(nf):                                                 # a lost chain of 3 clusters
    base=(rsvd+k*fatsz)*512
    for c,v in ((5000,5001),(5001,5002),(5002,0x0FFFFFFF)):
        f.seek(base+c*4); f.write(struct.pack('<I',v))
f.close()
PY
fsck.fat -n "$L" >/dev/null 2>&1 && bad "test card should be damaged" || ok "test card is damaged as intended"
IMGSHA=$(sha256sum "$T/gopro.img" | cut -c1-64)
MODE=scan G camera --device "$L" > "$T/o" 2>&1
expect "GoPro recognised" "GADGET: gopro" "$T/o"; expect "scan: file system errors found in plain words" "FOUND: the .* file system has errors: .*ejected" "$T/o"
refuse "scan: nothing changed" "FIXED" "$T/o"
mount -o noatime "$L" /mnt/ggp
MODE=auto G camera --device "$L" --to "$W/rec" > "$T/o" 2>&1; cat "$T/o" | sed 's/^/      > /'
expect "auto: card repaired and verified clean" "FIXED the card .* file system was repaired and checks clean" "$T/o"
expect "auto: cut-off video found" "GX010002.MP4: the recording was cut off" "$T/o"
expect "auto: low-res copy noticed" "low-resolution copy of it is fine" "$T/o"
expect "auto: empty video found" "GX010003.MP4: the file is empty" "$T/o"
expect "auto: damaged photo found" "1 photo\(s\) are cut off" "$T/o"
expect "auto: broken videos copied off" "FIXED copied 2 damaged video" "$T/o"
expect "auto: next step is Repair broken files" "Repair broken files.* choose this folder: .*/rec" "$T/o"
expect "GoPro tip shown" "GoPro's own repair" "$T/o"
noleak "gopro" "$T/o"
[ -s "$W/rec/DCIM/100GOPRO/GX010002.MP4" ] && cmp -s "$W/rec/DCIM/100GOPRO/GX010002.MP4" "$MEDIA/cut.mp4" && ok "copied video is byte-identical" || bad "copy differs"
umount /mnt/ggp
fsck.fat -n "$L" >/dev/null 2>&1 && ok "fsck.fat agrees: clean" || bad "fsck.fat still unhappy"
G undo > "$T/o" 2>&1
[ "$(sha256sum "$T/gopro.img" | cut -c1-64)" = "$IMGSHA" ] && ok "undo put the damaged card back byte for byte" || bad "image differs after undo"

echo "=== 4. DJI, dash cam and camera cards (exFAT) are told apart"
L=$(img dji 64M); mkfs.exfat -L DJI "$L" >/dev/null; mkdir -p /mnt/gdj; mount "$L" /mnt/gdj
mkdir -p /mnt/gdj/DCIM/100MEDIA; cp "$MEDIA/good.mp4" /mnt/gdj/DCIM/100MEDIA/DJI_0001.MP4; cp "$MEDIA/zerotail.mp4" /mnt/gdj/DCIM/100MEDIA/DJI_0002.MP4; umount /mnt/gdj
L2=$(img dash 64M); mkfs.exfat -L DASHCAM "$L2" >/dev/null; mkdir -p /mnt/gdc; mount "$L2" /mnt/gdc
mkdir -p /mnt/gdc/DCIM/Movie/RO /mnt/gdc/DCIM/Photo
cp "$MEDIA/good.mp4" /mnt/gdc/DCIM/Movie/2024_0101_120000_001F.MP4; cp "$MEDIA/cut.mp4" /mnt/gdc/DCIM/Movie/RO/2024_0101_120300_002F.MP4
cp "$MEDIA/cut.ts" /mnt/gdc/DCIM/Movie/2024_0101_120600_003F.TS; umount /mnt/gdc
L3=$(img cam 64M); mkfs.fat -F 32 -n CANON "$L3" >/dev/null; mkdir -p /mnt/gca; mount "$L3" /mnt/gca
mkdir -p /mnt/gca/DCIM/100CANON; cp "$MEDIA/good.jpg" /mnt/gca/DCIM/100CANON/IMG_0001.JPG; cp "$MEDIA/cut.avi" /mnt/gca/DCIM/100CANON/MVI_0002.AVI; umount /mnt/gca
for x in "$L:dji" "$L2:dashcam" "$L3:camera"; do
  MODE=scan G detect --device "${x%%:*}" > "$T/o" 2>&1; expect "unmounted card read raw and recognised as ${x##*:}" "GADGET: ${x##*:} " "$T/o"; done
mount "$L2" /mnt/gdc; MODE=scan G camera --device "$L2" > "$T/o" 2>&1
expect "dash cam: protected recording counted" "1 protected event recording" "$T/o"
expect "dash cam: cut TS found" "003F.TS: the last part" "$T/o"
expect "dash cam: fake-card check pointed to" "Test this drive's real size" "$T/o"; umount /mnt/gdc
mount "$L" /mnt/gdj; MODE=scan G camera --device "$L" > "$T/o" 2>&1; expect "DJI: zeroed video found" "DJI_0002.MP4: the file is damaged" "$T/o"; umount /mnt/gdj
mount "$L3" /mnt/gca; MODE=scan G camera --device "$L3" > "$T/o" 2>&1; expect "camera: cut AVI found" "MVI_0002.AVI: the recording was cut off" "$T/o"; umount /mnt/gca

echo "=== 5. 3D printer card (Creality): 512-byte clusters, two firmware files, then firmware + format"
L=$(img printer 96M); mkfs.fat -F 32 -s 1 -n PRINTER "$L" >/dev/null; mkdir -p /mnt/gpr; mount "$L" /mnt/gpr
python3 -c "
import struct,os
fw=struct.pack('<II',0x20010000,0x08007145)+os.urandom(200000)
open('/mnt/gpr/firmware-old.bin','wb').write(fw); open('$T/new-fw.bin','wb').write(struct.pack('<II',0x2000C000,0x08007101)+os.urandom(150000))
open('/mnt/gpr/broken.bin','wb').write(b'\0'*65536); open('$T/screen.bin','wb').write(os.urandom(70000))"
printf 'G28\nG1 X10\n' > /mnt/gpr/benchy.gcode; touch -d '2024-01-01' /mnt/gpr/broken.bin
MODE=auto G printer --device "$L" > "$T/o" 2>&1; cat "$T/o" | sed 's/^/      > /'
expect "printer card recognised" "GADGET: printer" "$T/o"; expect "4 KB cluster advice" "Creality recommends FAT32 with 4 KB" "$T/o"
expect "valid firmware recognised" "firmware-old.bin: looks like firmware" "$T/o"; expect "blank firmware flagged" "broken.bin: the file starts with blanks" "$T/o"
expect "extra firmware moved off" "FIXED left one firmware file \(firmware-old.bin\)" "$T/o"; noleak "printer" "$T/o"
MODE=auto G printer firmware "$T/screen.bin" --device "$L" > "$T/o" 2>&1; expect "non-firmware .bin refused" "Not put on the card" "$T/o"
MODE=auto G printer firmware "$T/new-fw.bin" --device "$L" --sha256 0000 > "$T/o" 2>&1; expect "wrong checksum refused" "fingerprint doesn't match" "$T/o"
H=$(sha256sum "$T/new-fw.bin" | cut -c1-64)
MODE=auto G printer firmware "$T/new-fw.bin" --device "$L" --sha256 "$H" > "$T/o" 2>&1; cat "$T/o" | sed 's/^/      > /'
expect "firmware placed with a fresh 8.3 name and verified" "FIXED firmware copied to the card as FW[0-9]{6}.bin and verified" "$T/o"; noleak "printer firmware" "$T/o"
MODE=auto G printer format --device "$L" > "$T/o" 2>&1; expect "format refused without --yes-format" "Add --yes-format" "$T/o"
MODE=auto G printer format --device "$L" --yes-format > "$T/o" 2>&1; cat "$T/o" | sed 's/^/      > /'
expect "formatted FAT32 4 KB" "FIXED the card is now FAT32 with 4 KB clusters" "$T/o"; expect "files copied back" "FIXED the card's files were copied back" "$T/o"
[ -f /mnt/gpr/benchy.gcode ] && ok "G-code still on the card after format" || bad "G-code missing after format"
MODE=scan G printer --device "$L" > "$T/o" 2>&1; expect "after format: 4 KB clusters confirmed" "FAT32 with 4 KB clusters \(what printers want\)" "$T/o"
umount /mnt/gpr

echo "=== 6. Klipper printer's Pi system card (ext4): printer.cfg corrupted by a power cut"
L=$(img klipper 64M); mkfs.ext4 -q -L rootfs "$L"; mkdir -p /mnt/gkl; mount "$L" /mnt/gkl
C=/mnt/gkl/home/pi/printer_data/config; mkdir -p $C /mnt/gkl/home/pi/printer_data/logs
GOOD='[mcu]\nserial: /dev/serial/by-id/usb-Klipper_stm32f103xe-if00\n\n[printer]\nkinematics: cartesian\nmax_velocity: 300\nmax_accel: 3000\n\n[include macros.cfg]\n\n[extruder]\nstep_pin: PB3\n'
printf "$GOOD" > $C/printer-20240101_120000.cfg; printf '[gcode_macro START]\ngcode:\n  G28\n' > $C/macros.cfg
printf "$GOOD"'#*# <---------------------- SAVE_CONFIG ---------------------->\n#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.\n#*#\n#*# [extruder]\n#*# pid_Kp = 22.2\n' > $C/printer-20240301_120000.cfg
printf '[mcu]\nserial: /dev/x\n[printer\nkinematics cartesian\n' > $C/printer-20240401_120000.cfg
python3 -c "d=open('$C/printer-20240301_120000.cfg','rb').read(); open('$C/printer.cfg','wb').write(d[:40]+b'\0'*500)"
chown -R 1000:1000 /mnt/gkl/home/pi
MODE=scan G klipper --root /mnt/gkl > "$T/o" 2>&1; expect "scan: corrupted printer.cfg found" "FOUND: printer_data/config/printer.cfg is broken: the file contains blank" "$T/o"
expect "scan: newest GOOD backup chosen (skips the broken newer one)" "last good copy: Klipper's backup printer-20240301_120000.cfg" "$T/o"
MODE=auto G klipper --root /mnt/gkl > "$T/o" 2>&1; cat "$T/o" | sed 's/^/      > /'
expect "auto: printer.cfg put back and validated" "FIXED printer_data/config/printer.cfg put back" "$T/o"; noleak "klipper" "$T/o"
cmp -s $C/printer.cfg $C/printer-20240301_120000.cfg && ok "printer.cfg equals the good backup" || bad "printer.cfg wrong"
[ "$(stat -c %u $C/printer.cfg)" = 1000 ] && ok "printer.cfg still owned by the printer's user" || bad "owner changed"
G undo > "$T/o" 2>&1; python3 -c "import sys; sys.exit(0 if b'\0' in open('$C/printer.cfg','rb').read() else 1)" && ok "undo put the broken file back (for inspection)" || bad "undo of klipper"
rm -f $C/printer-*.cfg; printf "===== Config file =====\n[mcu]\nserial = /dev/ttyAMA0\n\n[printer]\nkinematics = corexy\n=======================\n" > /mnt/gkl/home/pi/printer_data/logs/klippy.log
MODE=auto G klipper --root /mnt/gkl > "$T/o" 2>&1; expect "no backups: falls back to the config in klippy.log" "FIXED .*put back from the configuration Klipper last started with" "$T/o"
umount /mnt/gkl

echo "=== 7. Steam Deck game card (ext4): damaged bitmaps, repair with e2fsck undo file"
L=$(img deck 64M); mkfs.ext4 -q -L SteamDeck "$L"; mkdir -p /mnt/gsd; mount "$L" /mnt/gsd
mkdir -p /mnt/gsd/steamapps/common/Game; head -c 2000000 /dev/urandom > /mnt/gsd/steamapps/common/Game/data.pak
printf '"libraryfolder"\n{\n}\n' > /mnt/gsd/libraryfolder.vdf; umount /mnt/gsd
B=$(debugfs -R "bmap /steamapps/common/Game/data.pak 0" "$L" 2>/dev/null); debugfs -w -R "freeb $B 20" "$L" >/dev/null 2>&1
debugfs -w -R "ssv free_blocks_count 9" "$L" >/dev/null 2>&1
e2fsck -f -n "$L" >/dev/null 2>&1 && bad "deck card should be damaged" || ok "deck card is damaged as intended"
IMGSHA=$(sha256sum "$T/deck.img" | cut -c1-64)
MODE=auto G deck --device "$L" > "$T/o" 2>&1; cat "$T/o" | sed 's/^/      > /'
expect "Steam Deck card recognised (ext4 looked at read-only)" "GADGET: steamdeck" "$T/o"; expect "deck: repaired" "FIXED the card .*repaired and checks clean" "$T/o"
expect "deck: official recovery steps" "help.steampowered.com" "$T/o"; noleak "deck" "$T/o"
G undo > "$T/o" 2>&1; expect "deck undo ran" "FIXED every change" "$T/o"
[ "$(sha256sum "$T/deck.img" | cut -c1-64)" = "$IMGSHA" ] && ok "e2undo put the deck card back byte for byte" || bad "deck image differs after undo"
echo "--- 7b. same card while it is open (mounted)"
mount "$L" /mnt/gsd
MODE=auto G deck --device "$L" > "$T/o" 2>&1; expect "deck (mounted): repaired" "FIXED the card .*repaired and checks clean" "$T/o"
grep -q " /mnt/gsd ext4 ro" /proc/mounts && ok "deck card opened again read-only (keeps undo possible)" || bad "deck card not remounted read-only"
umount /mnt/gsd
G undo > "$T/o" 2>&1; expect "deck undo after a read-only reopen" "FIXED every change" "$T/o"
e2fsck -f -n "$L" >/dev/null 2>&1 && bad "after undo the damage should be back" || ok "undo brought back the exact pre-repair state (damage visible again)"

echo "=== 8. SteamOS recovery image check"
python3 -c "
import os; b=bytearray(os.urandom(4*1024*1024)); b[510:512]=b'\x55\xaa'; b[512:520]=b'EFI PART'; open('$T/steamdeck-repair-test.img','wb').write(b)"
bzip2 -k -f "$T/steamdeck-repair-test.img"; head -c 300 "$T/steamdeck-repair-test.img.bz2" > "$T/steamdeck-cut.img.bz2"
G deck image "$T/steamdeck-repair-test.img.bz2" > "$T/o" 2>&1; expect "good recovery image accepted" "OK: the SteamOS recovery image is complete" "$T/o"
G deck image "$T/steamdeck-cut.img.bz2" > "$T/o" 2>&1; expect "cut download refused" "incomplete|damaged" "$T/o"; noleak "deck image" "$T/o"

echo "=== 9. whole-machine scan finds every test card, with nothing leaking"
for f in switch32 gopro; do :; done
MODE=scan G > "$T/o" 2>&1; noleak "full scan" "$T/o"
for k in switch gopro dji dashcam camera printer steamdeck; do expect "full scan lists $k" "GADGET: $k " "$T/o"; done
echo; echo "RESULT: $PASS passed, $FAIL failed"
[ $FAIL -eq 0 ]
