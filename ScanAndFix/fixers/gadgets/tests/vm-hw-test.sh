#!/bin/bash
# Tests for hwfix.sh inside the Linux VM, as root. Start-up files are edited in a copy (HWFIX_ROOT), never the VM's own.
#   limactl shell <vm> -- sudo bash .../ScanAndFix/fixers/gadgets/tests/vm-hw-test.sh <writable work folder with media/ from make-media.sh>
set -u
HERE="$(cd "$(dirname "$0")/.." && pwd)"; W="${1:?work folder}"
T=/tmp/gadgets-hw; rm -rf "$T"; mkdir -p "$T"
export UNBRICK_STICK="$W/stick-hw"; rm -rf "$UNBRICK_STICK"; mkdir -p "$UNBRICK_STICK/ScanAndFix"
H() { bash "$HERE/hwfix.sh" "$@"; }
PASS=0; FAIL=0
ok()  { echo "PASS: $1"; PASS=$((PASS+1)); }
bad() { echo "FAIL: $1"; FAIL=$((FAIL+1)); }
expect() { if grep -q -E -- "$2" "$3"; then ok "$1"; else bad "$1 (wanted: $2)"; sed 's/^/      | /' "$3" | tail -15; fi; }
noleak() { if grep -q -E "command not found|No such file|syntax error|unbound variable|Permission denied|integer expression" "$2"; then bad "$1 leaked a raw error"; grep -E "command not found|No such file|syntax error|unbound|Permission denied|integer expression" "$2" | head -3; else ok "$1: no raw errors"; fi; }

echo "=== 1. Intel flicker (PSR errors in the kernel log): auto adds i915.enable_psr=0 to a copy of GRUB's settings"
R="$T/root1"; mkdir -p "$R/etc/default"; cp /etc/default/grub "$R/etc/default/grub"; cp "$R/etc/default/grub" "$T/grub.orig"
printf '[  5.1] i915 0000:00:02.0: [drm] *ERROR* CPU pipe A FIFO underrun\n[ 99.2] i915 0000:00:02.0: [drm] *ERROR* PSR aux error\n' > "$T/klog-intel"
HWFIX_ROOT="$R" HWFIX_KLOG="$T/klog-intel" MODE=scan H display > "$T/o" 2>&1
expect "scan: PSR problem found" "FOUND: Intel graphics reported screen-refresh errors" "$T/o"; cmp -s "$R/etc/default/grub" "$T/grub.orig" && ok "scan changed nothing" || bad "scan changed grub"
HWFIX_ROOT="$R" HWFIX_KLOG="$T/klog-intel" MODE=auto H display > "$T/o" 2>&1; sed 's/^/      > /' "$T/o"
expect "auto: option added" "FIXED added start-up option i915.enable_psr=0" "$T/o"; noleak "display" "$T/o"
( . "$R/etc/default/grub"; echo "$GRUB_CMDLINE_LINUX_DEFAULT" ) | grep -q "i915.enable_psr=0" && ok "GRUB line has i915.enable_psr=0 (as the shell sees it)" || bad "grub line wrong"
HWFIX_ROOT="$R" HWFIX_KLOG="$T/klog-intel" MODE=auto H display > "$T/o" 2>&1; expect "second run: already set, not added twice" "already set" "$T/o"
[ "$(grep -o 'i915.enable_psr=0' "$R/etc/default/grub" | wc -l)" = 1 ] && ok "option present exactly once" || bad "duplicated option"
HWFIX_ROOT="$R" H undo > "$T/o" 2>&1; expect "undo ran" "FIXED every change" "$T/o"
cmp -s "$R/etc/default/grub" "$T/grub.orig" && ok "undo restored GRUB settings byte for byte" || bad "grub differs after undo"

echo "=== 2. bad RAM fenced off (GRUB needs the \$ escaped; Raspberry Pi cmdline.txt doesn't)"
HWFIX_ROOT="$R" MODE=auto H ram-fence 0x7f3a1234 0x7f3a9999 0x12000000 > "$T/o" 2>&1; sed 's/^/      > /' "$T/o"
expect "two distinct 1 MB areas fenced" "FIXED added start-up option memmap=1M.*0x12000000" "$T/o"
V=$( . "$R/etc/default/grub"; echo "$GRUB_CMDLINE_LINUX_DEFAULT" ); echo "      GRUB value as grub-mkconfig sees it: $V"
echo "$V" | grep -q 'memmap=1M\\\$0x7f300000' && echo "$V" | grep -q 'memmap=1M\\\$0x12000000' && ok "both memmap entries kept, escaped the way GRUB needs (\\\$)" || bad "memmap escaping wrong"
HWFIX_ROOT="$R" MODE=auto H ram-fence nonsense > "$T/o" 2>&1; expect "bad address refused" "is not a memory address" "$T/o"
HWFIX_ROOT="$R" H undo > "$T/o" 2>&1; cmp -s "$R/etc/default/grub" "$T/grub.orig" && ok "undo removed the memory fence" || bad "fence not undone"
P="$T/pi"; mkdir -p "$P/boot/firmware"; echo "console=serial0,115200 console=tty1 root=PARTUUID=abcd-02 rootfstype=ext4 fsck.repair=yes rootwait" > "$P/boot/firmware/cmdline.txt"; cp "$P/boot/firmware/cmdline.txt" "$T/cmd.orig"
HWFIX_ROOT="$P" MODE=auto H ram-fence 0x3b400000 > "$T/o" 2>&1
[ "$(wc -l < "$P/boot/firmware/cmdline.txt")" = 1 ] && grep -q ' memmap=1M\$0x3b400000$' "$P/boot/firmware/cmdline.txt" && grep -q '^console=serial0' "$P/boot/firmware/cmdline.txt" && ok "Pi cmdline.txt: still one line, memmap appended" || { bad "Pi cmdline wrong"; cat "$P/boot/firmware/cmdline.txt"; }
HWFIX_ROOT="$P" MODE=auto H display-fix psr > "$T/o" 2>&1; grep -q ' i915.enable_psr=0' "$P/boot/firmware/cmdline.txt" && ok "Pi: second option added on the same line" || bad "pi second option"
HWFIX_ROOT="$P" H undo > "$T/o" 2>&1; HWFIX_ROOT="$P" H undo > "$T/o" 2>&1; cmp -s "$P/boot/firmware/cmdline.txt" "$T/cmd.orig" && ok "Pi: two undos restore cmdline.txt exactly" || bad "pi undo"
HWFIX_ROOT="$P" MODE=auto H display-fix nomodeset > "$T/o" 2>&1; expect "nomodeset is never automatic" "a person has to say yes" "$T/o"

echo "=== 3. battery charge limit (laptop sysfs, in a copy)"
B="$T/bat"; mkdir -p "$B/sys/class/power_supply/BAT0"; echo 100 > "$B/sys/class/power_supply/BAT0/charge_control_end_threshold"
HWFIX_ROOT="$B" H charge-limit 80 > "$T/o" 2>&1; expect "limit set" "FIXED the battery now stops charging at 80%" "$T/o"
HWFIX_ROOT="$B" H charge-limit 7 > "$T/o" 2>&1; expect "silly value refused" "Use: charge-limit" "$T/o"
HWFIX_ROOT="$B" H undo > "$T/o" 2>&1; [ "$(cat "$B/sys/class/power_supply/BAT0/charge_control_end_threshold")" = 100 ] && ok "undo restored 100%" || bad "charge limit undo"

echo "=== 4. failing disk: copy first (unreadable sectors), then repair the copy"
truncate -s 64M "$T/disk.img"; L=$(losetup -f --show "$T/disk.img"); mkfs.fat -F 32 -n FAILING "$L" >/dev/null
mkdir -p /mnt/ghw; mount "$L" /mnt/ghw; head -c 3000000 /dev/urandom > /mnt/ghw/photo.jpg; echo hello > /mnt/ghw/note.txt; umount /mnt/ghw
python3 -c "
import struct; f=open('$T/disk.img','r+b'); b=bytearray(f.read(512)); b[65]|=1; f.seek(0); f.write(b)"
S=$(blockdev --getsz "$L")
printf '0 40000 linear %s 0\n40000 16 error\n40016 %s linear %s 40016\n' "$L" $((S-40016)) "$L" | dmsetup create gadgets-failing
SHA0=$(sha256sum "$T/disk.img" | cut -c1-64)
rm -f "$W/failing-copy.img" "$W/failing-copy.img.map"
H clone /dev/mapper/gadgets-failing "$W/failing-copy.img" > "$T/o" 2>&1; sed 's/^/      > /' "$T/o"
expect "clone finished despite unreadable sectors" "FIXED copied to failing-copy.img" "$T/o"; expect "unreadable blocks reported" "could not be read" "$T/o"; noleak "clone" "$T/o"
H clone /dev/mapper/gadgets-failing "$W/failing-copy.img" > "$T/o" 2>&1; expect "same command again continues the copy (map file)" "continuing the earlier copy" "$T/o"
echo keep > "$T/precious.img"; H clone /dev/mapper/gadgets-failing "$T/precious.img" > "$T/o" 2>&1; expect "refuses to overwrite an unrelated existing file" "already exists" "$T/o"
[ "$(cat "$T/precious.img")" = keep ] && ok "that file was not touched" || bad "existing file overwritten"
HWFIX_NO_DDRESCUE=1 H clone /dev/mapper/gadgets-failing "$W/dd-copy.img" > "$T/o" 2>&1; sed 's/^/      > /' "$T/o"
expect "fallback copy without ddrescue also finishes" "FIXED copied to dd-copy.img" "$T/o"; expect "fallback reports unreadable blocks" "could not be read" "$T/o"; noleak "dd fallback" "$T/o"
cmp -s -n 20000000 "$W/dd-copy.img" "$T/disk.img" && ok "fallback copy matches the original before the bad spot" || bad "fallback copy content"; rm -f "$W/dd-copy.img"
H clone /dev/mapper/gadgets-failing "$L" > "$T/o" 2>&1; expect "refuses a whole disk as target without the flag" "yes-overwrite-target" "$T/o"
[ "$(sha256sum "$T/disk.img" | cut -c1-64)" = "$SHA0" ] && ok "the failing original was never written" || bad "original changed!"
H repair-copy "$W/failing-copy.img" > "$T/o" 2>&1; sed 's/^/      > /' "$T/o"; expect "copy repaired" "FIXED repaired the vfat file system in the copy" "$T/o"; noleak "repair-copy" "$T/o"
L2=$(losetup -f --show "$W/failing-copy.img"); fsck.fat -n "$L2" >/dev/null 2>&1 && ok "fsck agrees the copy is clean" || bad "copy still damaged"
mount -o ro "$L2" /mnt/ghw && [ "$(cat /mnt/ghw/note.txt)" = hello ] && ok "files readable from the repaired copy" || bad "files not readable"; umount /mnt/ghw
losetup -d "$L2"; dmsetup remove gadgets-failing; losetup -d "$L"; rm -f "$W/failing-copy.img" "$W/failing-copy.img.map"

echo "=== 5. read-only checks on this VM leak nothing"
MODE=scan H scan > "$T/o" 2>&1; noleak "full hardware scan" "$T/o"; expect "clock checked" "Clock \(CMOS battery\)" "$T/o"
H power-check > "$T/o" 2>&1 && ok "power-check: no battery means OK to start long repairs" || bad "power-check"
echo; echo "RESULT: $PASS passed, $FAIL failed"; [ $FAIL -eq 0 ]
