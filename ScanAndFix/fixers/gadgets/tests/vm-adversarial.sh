#!/bin/bash
# Adversarial tests for the gadgets fixer, inside a Linux VM, as root: odd character sets, read-only cards, a full stick,
# a full card, interruptions, undo pointed at the wrong card, every fix run twice, odd file names, unreadable sectors,
# read-only /etc for the hardware fixes.
#   limactl shell <vm> -- sudo bash .../tests/vm-adversarial.sh <writable work folder with media/> [code folder]
# The code folder defaults to the fixer next to this script (pass an older copy to see which problems it had).
set -u
HERE="$(cd "$(dirname "$0")/.." && pwd)"
W="${1:?work folder}"; CODE="${2:-$HERE}"; INT="${3:-$HERE/tests/interrupt.py}"; MEDIA="$W/media"
T=/tmp/gadgets-adv; umount -q /mnt/a* 2>/dev/null; rm -rf "$T"; mkdir -p "$T"
export UNBRICK_STICK="$T/stick" PYTHONDONTWRITEBYTECODE=1 UNBRICK_TEST_LOOP=1 HOME="$T/home"
unset SUDO_USER SUDO_UID SUDO_GID          # copies go to $HOME here, not the VM user's real home folder
mkdir -p "$UNBRICK_STICK/ScanAndFix" "$HOME"
G() { python3 -I "$CODE/gadgets.py" "$@"; }
PASS=0; FAIL=0
ok()  { echo "PASS: $1"; PASS=$((PASS+1)); }
bad() { echo "FAIL: $1"; FAIL=$((FAIL+1)); }
expect() { if grep -q -E -- "$2" "$3"; then ok "$1"; else bad "$1 (wanted: $2)"; sed 's/^/      | /' "$3" | tail -12; fi; }
refuse() { if grep -q -E -- "$2" "$3"; then bad "$1 (unwanted: $2)"; sed 's/^/      | /' "$3" | tail -12; else ok "$1"; fi; }
noleak() { if grep -q -E "Traceback|Error:|errno|Exception|unexpected|Permission denied|Read-only file system|No such file" "$2"; then bad "$1 leaked a raw or scary error"; grep -E "Traceback|Error:|errno|Exception|unexpected|Permission denied|Read-only|No such file" "$2" | head -3 | sed 's/^/      | /'; else ok "$1: plain words only"; fi; }
same() { [ "$(sha256sum "$1" | cut -c1-64)" = "$2" ] && ok "$3" || bad "$3"; }
img() { truncate -s "$2" "$T/$1.img"; losetup -f --show "$T/$1.img"; }
sha() { sha256sum "$1" | cut -c1-64; }
attr_of() { python3 -I -c "
import sys; sys.path.insert(0,'$HERE'); import fatfs
r=fatfs.Raw(sys.argv[1]); v=fatfs.Volume(r); e=v.find(sys.argv[2]); print(hex(e.attr) if e else 'none')" "$1" "$2"; }
dirty() { python3 - "$1" <<'PY'
import struct,sys
f=open(sys.argv[1],'r+b'); b=bytearray(f.read(512)); rsvd=struct.unpack_from('<H',b,14)[0]; fatsz=struct.unpack_from('<I',b,36)[0]
b[65]|=1; f.seek(0); f.write(b); f.seek(512+488); f.write(struct.pack('<I',12345))
for k in range(b[16]):
    base=(rsvd+k*fatsz)*512
    for c,v in ((5000,5001),(5001,0x0FFFFFFF)): f.seek(base+c*4); f.write(struct.pack('<I',v))
PY
}
newstick() { export UNBRICK_STICK="$T/stick-$1"; mkdir -p "$UNBRICK_STICK/ScanAndFix"; }
runs() { ls -1 "$UNBRICK_STICK/Quarantine/gadgets" 2>/dev/null | grep -c . ; }
cleanup() { umount -q /mnt/a* "$T"/full* 2>/dev/null; dmsetup remove adv-bad 2>/dev/null; for l in $(losetup -a | grep "$T" | cut -d: -f1); do losetup -d "$l" 2>/dev/null; done; }
trap cleanup EXIT
mkdir -p /mnt/a1 /mnt/a2 /mnt/a3

echo "=== 1. Switch card opened with a non-UTF-8 character set (Mac helper file named ._Café)"
newstick 1
L=$(img odd 96M); mkfs.fat -F 32 -n SWITCH "$L" >/dev/null; mount -o utf8 "$L" /mnt/a1
mkdir -p /mnt/a1/Nintendo/Contents/registered/0A/x.nca /mnt/a1/Nintendo/save
head -c 9000 /dev/urandom > /mnt/a1/Nintendo/Contents/registered/0A/x.nca/00; printf mac > "/mnt/a1/Nintendo/._Café.jpg"; printf mac > /mnt/a1/Nintendo/save/._x
umount /mnt/a1; mount -o iocharset=iso8859-1 "$L" /mnt/a1
python3 -c "import os; print('      name as Python sees it:', ascii([n for n in os.listdir('/mnt/a1/Nintendo') if n.startswith('._')]))"
MODE=auto G switch --device "$L" > "$T/o" 2>&1; noleak "odd character set" "$T/o"
expect "both helper files moved" "FIXED moved 2 Mac helper" "$T/o"
G undo > "$T/o" 2>&1; expect "undo ran" "FIXED every change" "$T/o"
python3 -c "import os,sys; sys.exit(0 if any(n.startswith('._Caf') for n in os.listdir('/mnt/a1/Nintendo')) else 1)" && ok "undo put ._Café back under its exact name" || bad "._Café not restored"
umount /mnt/a1; losetup -d "$L"

echo "=== 2. read-only (locked) cards: nothing changes, nothing scary, no empty undo records"
newstick 2
L=$(img rosw 96M); mkfs.fat -F 32 -n SWITCH "$L" >/dev/null; mount "$L" /mnt/a1
mkdir -p /mnt/a1/Nintendo/Contents/registered/0B/y.nca /mnt/a1/Nintendo/save /mnt/a1/DCIM
head -c 9000 /dev/urandom > /mnt/a1/Nintendo/Contents/registered/0B/y.nca/00; printf mac > /mnt/a1/.DS_Store; umount /mnt/a1; dirty "$T/rosw.img"; losetup -d "$L"
H=$(sha "$T/rosw.img"); L=$(losetup -r -f --show "$T/rosw.img"); mount -o ro "$L" /mnt/a1 2>/dev/null
N0=$(runs)
MODE=auto G switch --device "$L" > "$T/o" 2>&1; noleak "switch on a locked card" "$T/o"; sed 's/^/      > /' "$T/o" | grep -E "WARNING|FIXED" | head -5
refuse "locked card: nothing claimed fixed" "FIXED" "$T/o"
mountpoint -q /mnt/a1 && ok "locked card still open afterwards" || bad "locked card not opened again"
MODE=auto G camera --device "$L" --kind gopro > "$T/o" 2>&1; noleak "camera on a locked card" "$T/o"
umount /mnt/a1; losetup -d "$L"; same "$T/rosw.img" "$H" "locked card: not one byte changed"
[ "$(runs)" = "$N0" ] && ok "no empty undo records left behind" || bad "empty undo records left: $(runs) vs $N0"

echo "=== 3. the stick (and home folder) are full: plain words, the card is not touched"
newstick 3
mkdir -p "$T/full1" "$T/full2"; mount -t tmpfs -o size=2M tmpfs "$T/full1"; mount -t tmpfs -o size=1M tmpfs "$T/full2"
mkdir -p "$T/full1/ScanAndFix"; head -c 1900000 /dev/zero > "$T/full1/fill" 2>/dev/null; head -c 1040000 /dev/zero > "$T/full2/fill" 2>/dev/null
L=$(img fullgp 96M); mkfs.fat -F 32 -n GOPRO "$L" >/dev/null; mount "$L" /mnt/a1; mkdir -p /mnt/a1/DCIM/100GOPRO /mnt/a1/Nintendo/save /mnt/a1/Nintendo/Album
cp "$MEDIA/good.mp4" /mnt/a1/DCIM/100GOPRO/GX010001.MP4; printf mac > /mnt/a1/Nintendo/._save; umount /mnt/a1; dirty "$T/fullgp.img"
H=$(sha "$T/fullgp.img")      # left closed: opening a FAT card on Linux rewrites its free-space count by itself
UNBRICK_STICK="$T/full1" HOME="$T/full2" MODE=auto G switch --device "$L" > "$T/o" 2>&1; sed 's/^/      > /' "$T/o" | grep -E "WARNING|FIXED|full" | head -4
noleak "full stick" "$T/o"; expect "says the stick is full" "full or read-only" "$T/o"; refuse "nothing claimed fixed" "FIXED" "$T/o"
same "$T/fullgp.img" "$H" "full stick: card not changed"
mount -o ro "$L" /mnt/a1; [ -e /mnt/a1/Nintendo/._save ] && ok "helper file still on the card (not lost)" || bad "helper file gone"; umount /mnt/a1
echo "--- 3b. same, with the card open: the Mac helper file can't be moved to a full stick"
L=$(img fullsw 96M); mkfs.fat -F 32 -n SWITCH "$L" >/dev/null; mount -o noatime "$L" /mnt/a1; mkdir -p /mnt/a1/Nintendo/save /mnt/a1/Nintendo/Album
head -c 400000 /dev/urandom > /mnt/a1/Nintendo/._big; H=$(sha256sum /mnt/a1/Nintendo/._big | cut -c1-64)
UNBRICK_STICK="$T/full1" HOME="$T/full2" MODE=auto G switch --device "$L" > "$T/o" 2>&1; noleak "full stick, open card" "$T/o"
expect "says the helper file stayed" "stayed on the card" "$T/o"
mountpoint -q /mnt/a1 && ok "card open again afterwards" || bad "card left closed"
same /mnt/a1/Nintendo/._big "$H" "helper file still on the card, intact"; umount /mnt/a1
[ -z "$(find "$T/full1/Quarantine" -name '*big*' ! -name 'unused-*' 2>/dev/null)" ] && ok "no half copy left posing as a backup" || bad "half copy left in quarantine"
umount "$T/full1" "$T/full2"

echo "=== 4. the card is full: firmware is not half-copied, the old firmware stays"
newstick 4
L=$(img fullpr 40M); mkfs.fat -F 32 -n PRINTER "$L" >/dev/null 2>&1; mount "$L" /mnt/a2
python3 -c "import struct,os; open('/mnt/a2/old.bin','wb').write(struct.pack('<II',0x20010000,0x08007145)+os.urandom(60000)); open('$T/fw.bin','wb').write(struct.pack('<II',0x20010000,0x08007145)+os.urandom(150000))"
printf 'G28\n' > /mnt/a2/a.gcode; dd if=/dev/zero of=/mnt/a2/filler bs=1M 2>/dev/null; sync
MODE=auto G printer firmware "$T/fw.bin" --device "$L" > "$T/o" 2>&1; noleak "firmware onto a full card" "$T/o"
expect "says there is no room" "enough free space" "$T/o"; [ -f /mnt/a2/old.bin ] && ok "old firmware left in place" || bad "old firmware moved away"
umount /mnt/a2; losetup -d "$L"

echo "=== 5. stopped (TERM) right after the repair ran, before it was recorded as finished"
newstick 5
L=$(img intgp 96M); mkfs.fat -F 32 -n GOPRO "$L" >/dev/null; mount "$L" /mnt/a1; mkdir -p /mnt/a1/DCIM/100GOPRO; cp "$MEDIA/good.mp4" /mnt/a1/DCIM/100GOPRO/GX010001.MP4; umount /mnt/a1
dirty "$T/intgp.img"; H=$(sha "$T/intgp.img"); mount -o noatime "$L" /mnt/a1
MODE=auto python3 -I "$INT" "$CODE" repair-term camera --device "$L" > "$T/o" 2>&1; noleak "stopped mid-repair" "$T/o"; expect "says how to undo" "Stopped. .*undo" "$T/o"
mountpoint -q /mnt/a1 && ok "card opened again after the stop" || bad "card left closed after the stop"
umount /mnt/a1; RUNID=$(ls -1 "$UNBRICK_STICK/Quarantine/gadgets" | tail -1)
echo "--- 5b. that unfinished record, pointed at a different card (an ext4 stick now at the same place)"
truncate -s 96M "$T/other.img"; mkfs.ext4 -q -L OTHER "$T/other.img"; mount -o loop "$T/other.img" /mnt/a3; echo precious > /mnt/a3/keep.txt; umount /mnt/a3
HO=$(sha "$T/other.img"); L2=$(losetup -f --show "$T/other.img")
G undo "$RUNID" --device "$L2" > "$T/o" 2>&1; noleak "undo on the wrong card" "$T/o"; expect "refuses the wrong card" "isn't the same card" "$T/o"
losetup -d "$L2"; same "$T/other.img" "$HO" "the other card was not written to"
G undo "$RUNID" > "$T/o" 2>&1; expect "undo on the right card" "FIXED every change" "$T/o"
same "$T/intgp.img" "$H" "interrupted repair undone byte for byte"
losetup -d "$L"

echo "=== 6. stopped (TERM) in the middle of setting Switch archive flags"
newstick 6
L=$(img intsw 96M); mkfs.fat -F 32 -n SWITCH "$L" >/dev/null; mount "$L" /mnt/a1
for i in 1 2 3; do mkdir -p /mnt/a1/Nintendo/Contents/registered/0$i/f$i.nca; head -c 7000 /dev/urandom > /mnt/a1/Nintendo/Contents/registered/0$i/f$i.nca/00; done
mkdir -p /mnt/a1/Nintendo/save; umount /mnt/a1; H=$(sha "$T/intsw.img"); mount "$L" /mnt/a1
MODE=auto python3 -I "$INT" "$CODE" rawwrite-term switch --device "$L" > "$T/o" 2>&1; noleak "stopped mid-flag" "$T/o"
mountpoint -q /mnt/a1 && ok "card opened again" || bad "card left closed"
MODE=auto G switch --device "$L" > "$T/o" 2>&1; expect "running again finishes the job" "FIXED set the archive flag|all correct" "$T/o"
MODE=auto G switch --device "$L" > "$T/o" 2>&1; refuse "third run changes nothing" "FIXED|FOUND" "$T/o"
umount /mnt/a1; fsck.fat -n "$L" >/dev/null 2>&1 && ok "card checks clean" || bad "card damaged"
G undo > "$T/o" 2>&1; G undo > "$T/o" 2>&1; G undo > "$T/o" 2>&1; expect "nothing left to undo" "Nothing left to undo|FIXED" "$T/o"
same "$T/intsw.img" "$H" "both runs undone: card byte for byte as before"
losetup -d "$L"

echo "=== 7. every fix twice: the second run finds nothing and copies nothing again"
newstick 7
L=$(img twice 96M); mkfs.fat -F 32 -n GOPRO "$L" >/dev/null; mount "$L" /mnt/a1; mkdir -p /mnt/a1/DCIM/100GOPRO /mnt/a1/MISC
cp "$MEDIA/cut.mp4" /mnt/a1/DCIM/100GOPRO/GX010002.MP4; cp "$MEDIA/good.mp4" /mnt/a1/DCIM/100GOPRO/GX010001.MP4; echo '{}' > /mnt/a1/MISC/version.txt; umount /mnt/a1
dirty "$T/twice.img"; mount -o noatime "$L" /mnt/a1
MODE=auto G camera --device "$L" > "$T/o1" 2>&1; MODE=auto G camera --device "$L" > "$T/o2" 2>&1
expect "first run repairs and copies" "FIXED copied 1 damaged" "$T/o1"; refuse "second run: nothing repaired or copied" "FIXED" "$T/o2"
expect "second run still says where the copies are" "the copies are in " "$T/o2"; expect "second run says it was already copied" "already copied off" "$T/o2"
[ "$(find "$HOME/Unbrick-Recovered" -name 'GX010002.MP4' | wc -l)" = 1 ] && ok "only one copy of the damaged video" || bad "video copied twice"
umount /mnt/a1; losetup -d "$L"
L=$(img deck2 64M); mkfs.ext4 -q -L SteamDeck "$L"; mount "$L" /mnt/a1; mkdir -p /mnt/a1/steamapps; head -c 900000 /dev/urandom > /mnt/a1/steamapps/g.pak; umount /mnt/a1
BL=$(debugfs -R "bmap /steamapps/g.pak 0" "$L" 2>/dev/null); debugfs -w -R "freeb $BL 20" "$L" >/dev/null 2>&1
MODE=auto G deck --device "$L" > "$T/o1" 2>&1; MODE=auto G deck --device "$L" > "$T/o2" 2>&1
expect "deck: first run repairs" "FIXED the card" "$T/o1"; refuse "deck: second run repairs nothing" "FIXED|FOUND" "$T/o2"; losetup -d "$L"
echo "--- klipper: fixed, edited by hand afterwards, then undone: the hand edit is kept"
newstick 7k
K=$T/kl/printer_data/config; mkdir -p $K; printf '[mcu]\nserial: /dev/x\n\n[printer]\nkinematics: corexy\n' > $K/printer-20240101_120000.cfg; printf '[mcu]\n\0\0' > $K/printer.cfg
MODE=auto G klipper --root $T/kl > "$T/o1" 2>&1; MODE=auto G klipper --root $T/kl > "$T/o2" 2>&1
expect "klipper fixed" "FIXED" "$T/o1"; refuse "klipper second run changes nothing" "FIXED|FOUND" "$T/o2"
echo "# my own edit" >> $K/printer.cfg; G undo > "$T/o" 2>&1; noleak "klipper undo" "$T/o"
ls "$UNBRICK_STICK"/Quarantine/gadgets/*/files/*.changed-later >/dev/null 2>&1 && grep -q "my own edit" "$UNBRICK_STICK"/Quarantine/gadgets/*/files/*.changed-later && ok "the later hand edit was kept, not lost" || bad "later hand edit lost"
G undo > "$T/o" 2>&1; expect "second undo: nothing left" "Nothing left to undo" "$T/o"

echo "=== 8. odd file names and unreadable sectors on a dash cam card"
newstick 8
L=$(img oddcam 128M); mkfs.exfat -L DASHCAM "$L" >/dev/null; mount "$L" /mnt/a1; D=/mnt/a1/DCIM/Movie; mkdir -p "$D/RO"
cp "$MEDIA/good.mp4" "$D/2024_0101_120000_001F.MP4"
for n in "-rf.MP4" "--to x.MP4" "a b'c (1).MP4" "日本語 ü.MP4" "$(printf 'L%.0s' $(seq 1 200)).MP4"; do cp "$MEDIA/cut.mp4" "$D/$n"; done
head -c 3000000 /dev/urandom > "$D/2024_0101_120300_002F.MP4"; cp "$MEDIA/good.mp4" "$D/RO/2024_0101_120600_003F.MP4"; sync
P=$(python3 -c "
import sys,os
sys.path.insert(0,'$HERE'); import fatfs
r=fatfs.Raw('$L'); v=fatfs.Volume(r); e=v.find('DCIM/Movie/2024_0101_120300_002F.MP4'); print((v.cluster_off(e.cluster)+1024*1024)//512)")
umount /mnt/a1; S=$(blockdev --getsz "$L")
printf '0 %s linear %s 0\n%s 64 error\n%s %s linear %s %s\n' "$P" "$L" "$P" $((P+64)) $((S-P-64)) "$L" $((P+64)) | dmsetup create adv-bad
mount -o ro /dev/mapper/adv-bad /mnt/a1
MODE=auto G camera --root /mnt/a1 --kind dashcam > "$T/o" 2>&1; noleak "odd names and bad sectors" "$T/o"
expect "all five odd-named videos found" "5 video\(s\) are damaged|6 video\(s\) are damaged" "$T/o"
expect "unreadable part reported in plain words" "could not be read|read error" "$T/o"
L200=$(printf 'L%.0s' $(seq 1 200)); miss=0
for n in "-rf.MP4" "--to x.MP4" "a b'c (1).MP4" "日本語 ü.MP4" "$L200.MP4"; do [ -f "$(find "$HOME/Unbrick-Recovered" -name "$n" -print -quit 2>/dev/null)" ] || { echo "      not copied: $n"; miss=$((miss+1)); }; done
[ $miss = 0 ] && ok "odd-named videos copied under their own names" || bad "$miss odd-named video(s) not copied"
umount /mnt/a1; dmsetup remove adv-bad; losetup -d "$L"

echo "=== 9. exFAT Switch card with folder entries split across clusters"
newstick 9
L=$(img xsplit 64M); mkfs.exfat -c 4096 -L SWX "$L" >/dev/null; mount "$L" /mnt/a1; R=/mnt/a1/Nintendo/Contents/registered/00; mkdir -p "$R" /mnt/a1/Nintendo/save
for i in $(seq 1 60); do d="$R/$(printf '%032x' $i).nca"; mkdir -p "$d"; printf x > "$d/00"; done; umount /mnt/a1
H=$(sha "$T/xsplit.img")
MODE=auto G switch --device "$L" > "$T/o" 2>&1; noleak "exFAT split entries" "$T/o"; sed 's/^/      > /' "$T/o" | grep -E "FIXED|WARNING" | head -3
expect "the rest were fixed and verified" "FIXED set the archive flag on [0-9]+ Switch folder.*verified" "$T/o"
fsck.exfat -n "$L" >/dev/null 2>&1 && ok "fsck.exfat: card clean after the edit" || bad "fsck.exfat unhappy"
G undo > "$T/o" 2>&1; same "$T/xsplit.img" "$H" "undo restored the exFAT card byte for byte"; losetup -d "$L"

echo "=== 10. hardware fixes: read-only /etc, a hand edit after the fix, the same memory fence twice"
newstick 10
R="$T/hwro"; mkdir -p "$R/etc/default"; printf 'GRUB_DEFAULT=0\nGRUB_CMDLINE_LINUX_DEFAULT='"'"'quiet splash'"'"'\n' > "$R/etc/default/grub"
mount --bind "$R/etc" "$R/etc"; mount -o remount,ro,bind "$R/etc"
HWFIX_ROOT="$R" MODE=auto bash "$CODE/hwfix.sh" display-fix psr > "$T/o" 2>&1; noleak "read-only /etc" "$T/o"; expect "says it couldn't be written" "could not be written|nothing was changed" "$T/o"
umount "$R/etc"; cp "$R/etc/default/grub" "$T/grub.orig"
HWFIX_ROOT="$R" MODE=auto bash "$CODE/hwfix.sh" ram-fence 0x7f3a1234 > "$T/o" 2>&1; HWFIX_ROOT="$R" MODE=auto bash "$CODE/hwfix.sh" ram-fence 0x7f3a9999 > "$T/o2" 2>&1
expect "same 1 MB area twice: already set" "already set" "$T/o2"; refuse "nothing added the second time" "FIXED" "$T/o2"
( . "$R/etc/default/grub"; echo "$GRUB_CMDLINE_LINUX_DEFAULT" ) | grep -q '^quiet splash memmap' && ok "single-quoted GRUB line kept its words" || bad "grub words lost"
echo "# my own edit" >> "$R/etc/default/grub"; HWFIX_ROOT="$R" bash "$CODE/hwfix.sh" undo > "$T/o" 2>&1; noleak "hw undo" "$T/o"
cmp -s "$R/etc/default/grub" "$T/grub.orig" && ok "undo restored GRUB settings" || bad "grub not restored"
grep -l "my own edit" "$UNBRICK_STICK"/Quarantine/gadgets-hw/*/files/before-undo-* >/dev/null 2>&1 && ok "the hand edit made after the fix was kept" || bad "hand edit lost by undo"
truncate -s 8M "$T/src.img"; head -c 8M /dev/urandom > "$T/src.img"
HWFIX_NO_DDRESCUE=1 timeout -s TERM 0.05 bash "$CODE/hwfix.sh" clone "$T/src.img" "$T/copy.img" >/dev/null 2>&1
[ -f "$T/copy.img.unfinished" ] || { : > "$T/copy.img"; : > "$T/copy.img.unfinished"; }
HWFIX_NO_DDRESCUE=1 bash "$CODE/hwfix.sh" clone "$T/src.img" "$T/copy.img" > "$T/o" 2>&1; expect "an interrupted plain copy can be started again" "FIXED copied to copy.img" "$T/o"
cmp -s "$T/src.img" "$T/copy.img" && ok "restarted copy is complete" || bad "restarted copy differs"

echo "=== 11. scan only: a damaged card, open and closed, is not changed by one byte and no undo record is made"
newstick 11; export HOME="$T/home11"; mkdir -p "$HOME"
L=$(img scan 96M); mkfs.fat -F 32 -n GOPRO "$L" >/dev/null; mount "$L" /mnt/a1; mkdir -p /mnt/a1/DCIM/100GOPRO /mnt/a1/Nintendo/save
cp "$MEDIA/cut.mp4" /mnt/a1/DCIM/100GOPRO/GX010009.MP4; printf mac > /mnt/a1/Nintendo/._save; mkdir -p /mnt/a1/Nintendo/Contents/registered/01/z.nca; printf x > /mnt/a1/Nintendo/Contents/registered/01/z.nca/00
umount /mnt/a1; dirty "$T/scan.img"; H=$(sha "$T/scan.img")
for k in "" switch camera printer deck card detect; do MODE=scan G $k --device "$L" > "$T/o" 2>&1; noleak "scan ${k:-all}" "$T/o"; refuse "scan ${k:-all}: nothing fixed" "FIXED|UNDO:" "$T/o"; done
same "$T/scan.img" "$H" "scan only: card not changed by one byte"
[ "$(runs)" = 0 ] && ok "scan only: no undo records" || bad "scan left $(runs) undo record(s)"
[ ! -e "$HOME/Unbrick-Recovered" ] && ok "scan only: nothing copied to the home folder" || bad "scan wrote to the home folder"
losetup -d "$L"

echo; echo "RESULT: $PASS passed, $FAIL failed"
[ $FAIL -eq 0 ]
