#!/bin/bash
# Boot doctor tests: run as root inside a Linux VM (e.g. limactl shell rstest -- sudo bash run-vm.sh <base.img> [case...]).
# base.img = GPT disk image, p1 ESP + p2 Debian root with GRUB installed (see mkbase.sh next to it).
# Each case: copy the image, break it one way, check the doctor finds it (scan), fixes it (auto), the fix holds
# (scan again), and undo puts the broken state back.
set -u
BASE=$1; shift
HERE=$(cd "$(dirname "$0")" && pwd); BD="$HERE/../ScanAndFix/bootdoctor.py"
WORK=$(dirname "$BASE")/work; mkdir -p "$WORK"
export UNBRICK_STICK=${BD_STICK:-$(dirname "$BASE")/stick}; rm -rf $UNBRICK_STICK; mkdir -p $UNBRICK_STICK
PASS=0; FAIL=0; L=""
ok()  { echo "   PASS $*"; PASS=$((PASS+1)); }
bad() { echo "   FAIL $*"; FAIL=$((FAIL+1)); }
attach() { L=$(losetup -fP --show "$1"); udevadm settle; sleep 1; }
detach() { umount -R /mnt/bdt 2>/dev/null; for m in $(grep "$L" /proc/mounts | cut -d' ' -f2 | sort -r); do umount "$m"; done; losetup -d "$L"; }
mnt() { mkdir -p /mnt/bdt; mount "${L}p$1" /mnt/bdt; }
umnt() { umount /mnt/bdt; }
doc() { MODE=$1 python3 "$BD" doctor --disk "$L" 2>&1 | tee "$WORK/out.txt" | sed 's/^/      | /' >&2; }
has() { grep -q -- "$1" "$WORK/out.txt"; }
undo() { python3 "$BD" undo > "$WORK/out.txt" 2>&1; sed 's/^/      u /' "$WORK/out.txt" >&2; }

newimg() { cp --sparse=always "$BASE" "$WORK/case.img"; attach "$WORK/case.img"; }
case_run() {   # name, break-cmds (with /mnt/bdt = partition $2), part, scan-expect, after-fix-not-expect, [env]
  local name=$1 part=$2 brk=$3 expect=$4
  echo "== $name"; newimg
  mnt "$part"; eval "$brk"; umnt
  doc scan; has "$expect" && ok "scan finds: $expect" || bad "scan didn't find: $expect"
  [ -z "$(ls $UNBRICK_STICK/Undo/bootdoctor 2>/dev/null)" ] && ok "scan changed nothing" || bad "scan wrote undo data"
  doc auto; has FIXED && ok "auto applied a fix" || bad "auto didn't fix"
  doc scan; has "$expect" && bad "still broken after fix: $expect" || ok "fixed for good"
  undo; has "undone" && ok "undo ran" || bad "undo failed"
  doc scan; has "$expect" && ok "undo brought the old state back" || bad "undo didn't restore"
  rm -rf $UNBRICK_STICK/Undo; detach
}
want() { for c in "${CASES[@]}"; do [ "$c" = "$1" ] && return 0; done; [ ${#CASES[@]} -eq 0 ]; }
CASES=("$@")

if want healthy; then
  echo "== healthy (only the fallback loader is missing in the base image)"; newimg
  doc scan; has "ok: GRUB's settings start" && ok "grub ok" || bad "grub not ok"; has "complete start-up bundle" && ok "initrd ok" || bad "initrd"
  has "fallback loader" && ok "notices missing fallback" || bad "no fallback note"
  doc auto; mnt 1; ls /mnt/bdt/EFI/BOOT/BOOTAA64.EFI >/dev/null 2>&1 && ok "fallback restored" || bad "no fallback"; umnt
  undo; mnt 1; [ -e /mnt/bdt/EFI/BOOT ] && bad "undo left EFI/BOOT" || ok "undo removed EFI/BOOT"; umnt
  efibootmgr | grep -q "Debian" && bad "efi entry left behind after undo" || ok "efi entry removed by undo"
  rm -rf $UNBRICK_STICK/Undo; detach
fi
want fstabroot && case_run fstab-root 2 'sed -i "1s/UUID=[^ ]*/UUID=11111111-2222-3333-4444-555555555555/" /mnt/bdt/etc/fstab' "opens / from UUID=1111"
want fstabextra && case_run fstab-extra 2 'echo "UUID=99999999-2222-3333-4444-555555555555 /data ext4 defaults 0 2" >> /mnt/bdt/etc/fstab' "a disk that isn't connected"
want grubdefault && case_run grub-default 2 'sed -i "s/^GRUB_CMDLINE_LINUX=.*/GRUB_CMDLINE_LINUX=\"root=UUID=11111111-2222-3333-4444-555555555555\"/" /mnt/bdt/etc/default/grub; sed -i "s/root=UUID=[^ ]*/root=UUID=11111111-2222-3333-4444-555555555555/" /mnt/bdt/boot/grub/grub.cfg' "forces root=UUID=1111"
want grubroot && case_run grub-root 2 'sed -i "s/root=UUID=[^ ]*/root=UUID=11111111-2222-3333-4444-555555555555/" /mnt/bdt/boot/grub/grub.cfg' "which isn't this disk"
want grubmissing && case_run grub-missing 2 'rm /mnt/bdt/boot/grub/grub.cfg' "grub.cfg) is missing"
want stub && case_run esp-stub 1 'printf "search.fs_uuid 11111111-2222-3333-4444-555555555555 root\nset prefix=(\\\$root)/boot/grub\nconfigfile \\\$prefix/grub.cfg\n" > /mnt/bdt/EFI/debian/grub.cfg' "looks for a disk 1111"
want initrdcut && case_run initrd-cut 2 'f=$(ls /mnt/bdt/boot/initrd.img-*); truncate -s $(( $(stat -c%s $f) / 2 )) $f' "cut off"
want initrdempty && case_run initrd-empty 2 'f=$(ls /mnt/bdt/boot/initrd.img-*); : > $f' "empty (0 bytes)"
want initrdgone && case_run initrd-gone 2 'rm /mnt/bdt/boot/initrd.img-*' "initramfs) is missing"
if want espwiped; then
  echo "== esp wiped (GRUB reinstall needs the typed disk name)"; newimg; mnt 1; rm -rf /mnt/bdt/EFI/debian; umnt
  doc scan; has "has no boot loader" && ok "scan finds missing loader" || bad "missing loader not found"
  doc auto; has "needs the disk's name typed" && ok "refuses without typed name" || bad "reinstalled without confirmation"
  BOOTDOCTOR_CONFIRM=$(basename $L) doc auto; has "FIXED reinstalled GRUB" && ok "reinstalled with typed name" || bad "no reinstall"
  doc scan; has "has no boot loader" && bad "still missing" || ok "loader back"
  mnt 1; ls /mnt/bdt/EFI/debian/grubaa64.efi >/dev/null && ok "grubaa64.efi present" || bad "no grub efi"; umnt
  undo; doc scan; has "has no boot loader" && ok "undo restored old state" || bad "undo"
  rm -rf $UNBRICK_STICK/Undo; detach
fi
if want modules; then
  echo "== kernel without drivers (explain only)"; newimg; mnt 2; mv /mnt/bdt/lib/modules /mnt/bdt/lib/modules.x; umnt
  doc auto; has "no matching drivers folder" && ok "found missing modules" || bad "missing modules not found"
  has "Reinstall that kernel package" && ok "explains reinstall" || bad "no explanation"; undo; rm -rf $UNBRICK_STICK/Undo; detach
fi
if want journal; then
  echo "== journal of a failed start"; newimg
  systemd-run --unit=bdtest-broken --wait /bin/false >/dev/null 2>&1; journalctl --flush; sleep 1
  mnt 2; mkdir -p /mnt/bdt/var/log/journal; cp -r /var/log/journal/* /run/log/journal/* /mnt/bdt/var/log/journal/ 2>/dev/null; umnt
  doc scan; has "first failure was" && ok "reads first failure" || bad "no failure read from journal"
  rm -rf $UNBRICK_STICK/Undo; detach
  echo "== no journal kept"; newimg; mnt 2; rm -rf /mnt/bdt/var/log/journal; umnt; doc auto; has "switched on keeping start-up logs" && ok "made /var/log/journal" || bad "journal dir"
  undo; mnt 2; [ -d /mnt/bdt/var/log/journal ] && bad "undo left journal dir" || ok "undo removed it"; umnt; rm -rf $UNBRICK_STICK/Undo; detach
fi
if want readonly; then
  echo "== the running system's disk and the stick are refused"
  MODE=auto python3 "$BD" doctor --disk /dev/vda > "$WORK/out.txt" 2>&1; grep -q "Not touched: /dev/vda" "$WORK/out.txt" && ok "vda refused" || bad "vda not refused"
fi
efibootmgr | grep -q "Debian" && bad "a test start-up entry was left in the VM firmware" || ok "VM firmware list clean"
echo; echo "RESULT: $PASS passed, $FAIL failed"
