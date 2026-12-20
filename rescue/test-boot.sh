#!/bin/bash
# Test the drag-and-drop stick the way a real PC meets it: a plain FAT32 stick, files only copied on (no
# installer, no partitioning tool beyond what a phone or Windows does), started by UEFI firmware with SECURE
# BOOT ON. Runs QEMU + OVMF (x86_64, software emulation, so it is slow) and reads the screen with OCR.
#
#   bash rescue/test-boot.sh [RESCUE_OUT]        on a Mac: runs itself inside the Lima VM ($VM)
#
# Cases (each a different set of Secure Boot keys in the firmware):
#   old-pc     Microsoft 2011 certificates only (PCs that never got the 2023 update)
#   new-pc     Microsoft 2023 certificates only (PCs made or updated to trust only the new ones)
#   locked-pc  no Microsoft certificates (the PC refuses the stick: must NOT start, nothing else must happen)
# For old-pc the whole hands-free path runs unattended: countdown -> repair of a test "internal disk" -> report
# written onto the stick -> restart -> second start sees it already ran and switches off.
# For new-pc a key cancels the countdown and the menu must show "Secure Boot: on".
# Screenshots go to $SHOTS. Needs: qemu-system-x86 ovmf mtools dosfstools python3-virt-firmware tesseract-ocr.
set -u
VM=${VM:-unbrick-rescueos}
HERE=$(cd "$(dirname "$0")" && pwd); REPO=$(cd "$HERE/.." && pwd)
RESCUE=${1:-${REPAIRSTICK_HOME:-$HOME/RepairStick}/build/rescueos/out}
SHOTS=${SHOTS:-$(dirname "$RESCUE")/screens}
if [ "$(uname -s)" = Darwin ]; then
  # the VM cannot read this repo's git data, so hand over the hands-free repair script (still on its own branch)
  EXTRA=$(dirname "$RESCUE")/test-extra; rm -rf "$EXTRA"; mkdir -p "$EXTRA"
  [ -f "$REPO/ScanAndFix/offline-repair.sh" ] || git -C "$REPO" show ag/handsfree:ScanAndFix/offline-repair.sh > "$EXTRA/offline-repair.sh" 2>/dev/null || rm -f "$EXTRA/offline-repair.sh"
  exec limactl shell "$VM" -- env SHOTS="$SHOTS" CASES="${CASES:-}" EXTRA="$EXTRA" bash "$HERE/test-boot.sh" "$RESCUE"
fi
T=${T:-/var/tmp/unbrick-boottest}
CASES=${CASES:-old-pc new-pc locked-pc}
CODE=/usr/share/OVMF/OVMF_CODE_4M.secboot.fd
CERTS=/usr/lib/python3/dist-packages/virt/firmware/certs
MSGUID=77fa9abd-0359-4d32-bd60-28f4e78f784b
PASS=0; FAIL=0
ok()  { echo "  PASS: $*"; PASS=$((PASS+1)); }
bad() { echo "  FAIL: $*"; FAIL=$((FAIL+1)); }
for c in qemu-system-x86_64 mcopy mkfs.vfat virt-fw-vars tesseract; do
  command -v $c >/dev/null || { echo "Missing $c (apt-get install qemu-system-x86 ovmf mtools dosfstools python3-virt-firmware tesseract-ocr)"; exit 1; }
done
[ -f "$RESCUE/EFI/BOOT/BOOTX64.EFI" ] || { echo "No rescue system in $RESCUE: build it first (rescue/build-rescue.sh)"; exit 1; }
rm -rf "$T"; mkdir -p "$T" "$SHOTS"; cd "$T" || exit 1

echo "== the stick: rescue system + Unbrick app files, copied onto plain FAT32 (like a phone does)"
S=$T/stick; mkdir -p "$S"
cp -r "$RESCUE"/. "$S"/
for f in ScanAndFix Guide brand README.md LICENSE Unbrick.desktop; do [ -e "$REPO/$f" ] && cp -r "$REPO/$f" "$S/"; done
if [ ! -f "$S/ScanAndFix/offline-repair.sh" ]; then   # the hands-free repair lives on its own branch until merged
  if [ -s "${EXTRA:-/nonexistent}/offline-repair.sh" ]; then cp "$EXTRA/offline-repair.sh" "$S/ScanAndFix/"
  else git -C "$REPO" show ag/handsfree:ScanAndFix/offline-repair.sh > "$S/ScanAndFix/offline-repair.sh" 2>/dev/null || rm -f "$S/ScanAndFix/offline-repair.sh"; fi
  [ -f "$S/ScanAndFix/offline-repair.sh" ] && echo "  (ScanAndFix/offline-repair.sh taken from branch ag/handsfree)"
fi
mkdir -p "$S/Reports" "$S/Quarantine" "$S/Learned"
MB=$(( $(du -sm "$S" | cut -f1) + 200 ))
truncate -s ${MB}M part.img
mkfs.vfat -F 32 -n "PHONE USB" part.img >/dev/null       # deliberately NOT named Unbrick: found by marker file
MTOOLS_SKIP_CHECK=1 mcopy -s -Q -i part.img "$S"/* ::/ || { echo "copying onto the FAT32 image failed"; exit 1; }
# a normal stick: one partition (MBR) that starts at 1 MB
truncate -s 1M stick.img; cat part.img >> stick.img; rm -f part.img
printf 'label: dos\nstart=2048, type=c\n' | sfdisk -q --wipe never stick.img >/dev/null 2>&1
cp stick.img stick-clean.img
echo "  stick image: $(du -h stick.img | cut -f1), FAT32, label 'PHONE USB'"

echo "== the computer's own disk (empty Linux file system, so the repair has something to check)"
truncate -s 256M disk.img; mkfs.ext4 -q -F -L computer disk.img

echo "== Secure Boot key sets"
cp /usr/share/OVMF/OVMF_VARS_4M.ms.fd vars-old-pc.fd                 # Debian's: Microsoft 2011 KEK + db
virt-fw-vars -i /usr/share/OVMF/OVMF_VARS_4M.fd -o vars-new-pc.fd --sb --enroll-generate "Test PC 2023" --no-microsoft \
  --microsoft-kek 2023 --add-db $MSGUID "$CERTS/WindowsUEFICA2023.pem" --add-db $MSGUID "$CERTS/MicrosoftUEFICA2023.pem" >/dev/null 2>&1
virt-fw-vars -i /usr/share/OVMF/OVMF_VARS_4M.fd -o vars-locked-pc.fd --sb --enroll-generate "Locked PC" --no-microsoft \
  --microsoft-kek none >/dev/null 2>&1
for v in old-pc new-pc locked-pc; do
  echo "  $v db: $(cd "$T" && rm -rf c-$v && mkdir c-$v && cd c-$v && virt-fw-vars -i ../vars-$v.fd --extract-certs >/dev/null 2>&1; ls | grep '^db-' | sed 's/^db-[0-9a-f-]*-//; s/\.pem$//' | paste -sd, -)"
done

mon() { python3 - "$T/$1.sock" "$2" <<'EOF'
import socket, sys, time
s = socket.socket(socket.AF_UNIX); s.settimeout(5)
try:
    s.connect(sys.argv[1]); time.sleep(0.2); s.recv(4096)
    s.sendall((sys.argv[2] + "\n").encode()); time.sleep(0.5); s.recv(4096)
except OSError: pass
EOF
}
shot() {   # screenshot as PNG (kept) plus a black-on-white copy for OCR (coloured menus confuse OCR)
  rm -f "$T/$1-now.ppm" "$T/$1-now.png"; mon "$1" "screendump $T/$1-now.ppm"; sleep 1
  [ -s "$T/$1-now.ppm" ] && python3 - "$T/$1-now" <<'EOF2'
import sys, zlib, struct
b = sys.argv[1]; d = open(b + ".ppm", "rb").read()
parts = d.split(maxsplit=4); w, h = int(parts[1]), int(parts[2]); px = parts[4]
def png(path, rows, color):
    raw = b"".join(b"\0" + r for r in rows)
    ch = lambda t, x: struct.pack(">I", len(x)) + t + x + struct.pack(">I", zlib.crc32(t + x) & 0xffffffff)
    open(path, "wb").write(b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2 if color else 0, 0, 0, 0))
                           + ch(b"IDAT", zlib.compress(raw, 6)) + ch(b"IEND", b""))
rows = [px[y * w * 3:(y + 1) * w * 3] for y in range(h)]
png(b + ".png", rows, True)
# two black-and-white copies: dark text on light areas, and light text on dark areas (read both)
lum = [bytes(255 if (r[i] * 3 + r[i+1] * 6 + r[i+2]) // 10 >= 100 else 0 for i in range(0, len(r), 3)) for r in rows]
png(b + "-ocr1.png", lum, False)
png(b + "-ocr2.png", [bytes(255 - v for v in r) for r in lum], False)
EOF2
  [ -s "$T/$1-now.png" ]
}
ocr() { { tesseract "$T/$1-now-ocr1.png" - ; tesseract "$T/$1-now-ocr2.png" - ; } 2>/dev/null | tr -s ' \n' ' '; }
start_vm() {   # $1 case
  rm -f "$T/$1.sock"
  qemu-system-x86_64 -machine q35,smm=on,accel=tcg -cpu max -smp 2 -m 2048 \
    -global driver=cfi.pflash01,property=secure,value=on \
    -drive if=pflash,format=raw,unit=0,readonly=on,file=$CODE \
    -drive if=pflash,format=raw,unit=1,file="$T/vars-$1.fd" \
    -device qemu-xhci,id=xhci -drive if=none,id=stick,format=raw,file="$T/stick.img" \
    -device usb-storage,bus=xhci.0,drive=stick,removable=on,bootindex=1 \
    -drive if=none,id=hd,format=raw,file="$T/disk.img" -device ide-hd,drive=hd,bus=ide.0,bootindex=2 \
    -nic none -vga std -display none -serial file:"$T/$1-serial.log" \
    -monitor unix:"$T/$1.sock",server,nowait &
  QPID=$!
}
wait_text() {   # $1 case, $2 regex, $3 seconds, $4 name for the screenshot kept on success
  local end=$((SECONDS + $3)) txt
  while [ $SECONDS -lt $end ]; do
    kill -0 $QPID 2>/dev/null || return 2
    if shot "$1"; then
      txt=$(ocr "$1")
      if printf '%s' "$txt" | grep -q -i -E "$2"; then cp "$T/$1-now.png" "$SHOTS/$1-$4.png"; LASTTXT=$txt; return 0; fi
      cp "$T/$1-now.png" "$SHOTS/$1-last.png"; LASTTXT=$txt
    fi
    sleep 4
  done
  return 1
}
stop_vm() { mon "$1" quit; sleep 2; kill $QPID 2>/dev/null; wait $QPID 2>/dev/null; }

for C in $CASES; do
  echo "== $C"
  cp stick-clean.img stick.img
  start_vm "$C"
  case $C in
    old-pc)
      if wait_text "$C" 'Starting in +[0-9]+ ?s' 900 countdown; then ok "old PC (2011 keys), Secure Boot on: Unbrick's countdown appears"
      else bad "old PC: no countdown. Screen said: ${LASTTXT:-nothing}"; stop_vm "$C"; continue; fi
      # leave it alone: it must repair, write the report, restart, and switch off on the second start
      end=$((SECONDS + 1800)); while [ $SECONDS -lt $end ] && kill -0 $QPID 2>/dev/null; do
        shot "$C" && cp "$T/$C-now.png" "$SHOTS/$C-last.png"; sleep 10; done
      if kill -0 $QPID 2>/dev/null; then bad "old PC: did not finish and switch off within 30 minutes"; stop_vm "$C"
      else ok "old PC: repaired, restarted, and switched itself off (repeat guard) with nobody touching it"; fi
      rep=$(MTOOLS_SKIP_CHECK=1 mdir -b -i stick.img@@1M ::/Reports 2>/dev/null | grep 'offline-repair-.*\.txt$' | head -1)
      if [ -n "$rep" ]; then
        MTOOLS_SKIP_CHECK=1 mtype -i stick.img@@1M "$rep" > "$SHOTS/old-pc-report.txt"
        ok "report written onto the FAT32 stick: ${rep##*/}"
        grep -q -E '/dev/sd[a-z][0-9]*: no errors|found /dev/sd' "$SHOTS/old-pc-report.txt" && ok "the report covers the computer's own disk" || bad "the report does not mention the computer's disk"
      else bad "no report on the stick"; fi
      MTOOLS_SKIP_CHECK=1 mdir -/ -b -i stick.img@@1M ::/ >/dev/null 2>&1 && ok "stick file system still readable after the repair" || bad "stick file system damaged";;
    new-pc)
      if wait_text "$C" 'Starting in +[0-9]+ ?s' 900 countdown; then ok "new PC (2023 keys only), Secure Boot on: Unbrick's countdown appears"
      else bad "new PC: no countdown. Screen said: ${LASTTXT:-nothing}"; stop_vm "$C"; continue; fi
      mon "$C" "sendkey c"
      if wait_text "$C" 'Secure Boot: *on' 120 menu; then ok "a key cancels the repair; the menu shows Secure Boot: on"
      else bad "menu with 'Secure Boot: on' not shown. Screen said: ${LASTTXT:-nothing}"; fi
      stop_vm "$C";;
    locked-pc)
      if wait_text "$C" 'Starting in|Unbrick repair' 300 started; then bad "a PC without Microsoft's keys started the stick (Secure Boot not enforced?)"
      else
        cp "$SHOTS/$C-last.png" "$SHOTS/$C-refused.png" 2>/dev/null
        ok "a PC that does not trust Microsoft's keys refuses the stick (screen: $(printf '%s' "${LASTTXT:-}" | cut -c1-120))"
      fi
      stop_vm "$C";;
  esac
done
echo
echo "Screenshots: $SHOTS"
echo "Boot test: $PASS passed, $FAIL failed"
[ $FAIL = 0 ]
