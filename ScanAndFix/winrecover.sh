#!/bin/bash
# Unbrick Windows Recover: repairs a Windows PC that won't start, from Unbrick's own rescue system (Linux).
# Every change is backed up first to the stick (Undo/windows-recover/<time>/) and can be put back with "undo".
#   bash winrecover.sh               menu
#   bash winrecover.sh <action>      startup | updates | drivers | safemode-on | safemode-off | viruses | files | undo
# Refuses BitLocker-locked and hibernated (Fast Startup) Windows disks for changes. Plain English only.
set -u
STICK=${STICK:-$(cd "$(dirname "$0")/.." && pwd)}
STAMP=$(date +%Y%m%d-%H%M%S); UNDO="$STICK/Undo/windows-recover"; LOG="$STICK/Reports/details/windows-recover.log"
mkdir -p "$UNDO" "$(dirname "$LOG")" 2>/dev/null || { UNDO=/tmp/unbrick-undo; LOG=/tmp/windows-recover.log; mkdir -p "$UNDO"; }
exec 2>>"$LOG"
say() { echo "  $*"; }
W=/mnt/unbrick-windows; E=/mnt/unbrick-esp   # WINRECOVER_DISK=/dev/sdX limits the search to one disk (the boot doctor sets it)
BOOTMGR='{9dea862c-5cdd-4e70-acc1-f32b344d4795}'

# ---------- find and open Windows ----------
find_windows() {
  local dev
  for dev in $(lsblk -rpno NAME,FSTYPE ${WINRECOVER_DISK:-} | awk '$2=="ntfs"{print $1}'); do
    mkdir -p "$W"; mountpoint -q "$W" && umount "$W"
    if ntfs-3g -o ro "$dev" "$W" 2>/dev/null; then
      if [ -d "$W/Windows/System32/config" ]; then umount "$W"; WINDEV=$dev; return 0; fi
      umount "$W"
    fi
  done
  for dev in $(lsblk -rpno NAME,FSTYPE ${WINRECOVER_DISK:-} | awk '$2=="BitLocker"{print $1}'); do
    say "Windows on $dev is locked with BitLocker. Unbrick can't change it from here without the recovery key."
    say "Find the key at aka.ms/myrecoverykey (on your phone), then use Windows' own repair screen."; return 2
  done
  say "No Windows was found on this computer's disks."; return 1
}
open_windows_rw() {
  find_windows || return 1
  # plain rw: ntfs-3g itself refuses a hibernated (Fast Startup) Windows, which is what we want ("remove_hiberfile=no" is rejected by ntfs-3g 2022+)
  # newer ntfs-3g opens it read-only instead of refusing, so look at what it really did
  STAMP=$(date +%Y%m%d-%H%M%S)   # each change gets its own undo folder
  while [ -e "$UNDO/$STAMP" ]; do sleep 1; STAMP=$(date +%Y%m%d-%H%M%S); done
  ntfs-3g -o rw "$WINDEV" "$W" 2>>"$LOG"; local rc=$?
  case ",$(findmnt -n -o OPTIONS --mountpoint "$W" 2>/dev/null | tail -1)," in *,ro,*) umount "$W"; rc=1;; esac
  if [ $rc != 0 ]; then
    say "Windows is hibernated or was shut down with Fast Startup, so it can't be changed safely from here."
    say "Start Windows if you can, choose Restart (not Shut down), then start from the stick again."
    say "If Windows won't start at all, use the Windows recovery screen: Troubleshoot > Advanced > Command Prompt."
    return 1
  fi
  return 0
}
close_windows() { sync; mountpoint -q "$W" && umount "$W"; mountpoint -q "$E" && umount "$E"; true; }
win_id() { lsblk -dno UUID "$WINDEV" 2>/dev/null | tr -d ' '; }
backup() {   # no good copy on the stick, no change
  local dst="$UNDO/$STAMP" to; to="$dst/$(echo "$1" | sed 's#^/##; s#/#__#g')"
  mkdir -p "$dst" && cp -r --preserve=timestamps "$1" "$to" && diff -rq "$1" "$to" >/dev/null && echo "$1" >> "$dst/files.txt" && win_id > "$dst/windows-disk.txt" && return 0
  rm -rf "$dst"; say "Couldn't save a copy to the stick first (is it full?), so nothing was changed."; return 1
}

find_esp() {
  # the stick has a partition like this too: only take one on Windows' own disk, or one that already starts Windows
  local dev wd sd d
  wd=$(lsblk -nrspo NAME,TYPE "$WINDEV" 2>/dev/null | awk '$2!="part"{print $1}' | tail -1)
  sd=$(lsblk -nrspo NAME,TYPE "$(findmnt -n -o SOURCE --target "$STICK" 2>/dev/null | head -1)" 2>/dev/null | awk '$2!="part"{print $1}' | tail -1)
  for dev in $(lsblk -rpno NAME,PARTTYPE,FSTYPE ${WINRECOVER_DISK:-} | awk 'tolower($2)=="c12a7328-f81f-11d2-ba4b-00a0c93ec93b" || $2=="0xef"{print $1}' |
      while read -r d; do case $d in "$wd"*) echo "1 $d";; *) echo "2 $d";; esac; done | sort -s -k1,1 | cut -d' ' -f2); do
    case $dev in "$wd"*) d=EFI;; *) d=EFI/Microsoft; [ -n "$sd" ] && case $dev in "$sd"*) continue;; esac;; esac
    mkdir -p "$E"; mountpoint -q "$E" && umount "$E"
    mount -t vfat "$dev" "$E" 2>>"$LOG" && { [ -d "$E/$d" ] && { ESPDEV=$dev; return 0; }; umount "$E"; }
  done
  return 1
}

# ---------- 1. fix start-up ----------
fix_startup() {
  open_windows_rw || return 1
  if [ -d /sys/firmware/efi ]; then
    if ! find_esp; then say "This PC starts the UEFI way, but its start-up partition (EFI) wasn't found."; close_windows; return 1; fi
    local src="$W/Windows/Boot/EFI" dst="$E/EFI/Microsoft/Boot"
    [ -f "$src/bootmgfw.efi" ] || { say "Windows' own start-up files are missing from Windows\\Boot\\EFI. Use Windows' recovery screen to reinstall."; close_windows; return 1; }
    if [ -d "$E/EFI/Microsoft" ]; then backup "$E/EFI/Microsoft" || { close_windows; return 1; }; fi
    if ! { mkdir -p "$dst" && cp -r "$src/." "$dst/" && sync && cmp -s "$src/bootmgfw.efi" "$dst/bootmgfw.efi"; }; then
      say "The start-up files could not be copied (is the start-up partition full?). Putting the old ones back."
      close_windows; [ -f "$UNDO/$STAMP/files.txt" ] && undo; return 1; fi
    if [ -f "$dst/BCD" ] && [ "$(head -c 4 "$dst/BCD")" = regf ]; then say "Windows' start-up settings (BCD) are present and readable."
    else
      say "Windows' start-up settings (BCD) are missing or damaged. A fresh one can only be built by Windows itself:"
      say "on the Windows recovery screen choose Troubleshoot > Advanced > Command Prompt and type:  bcdboot C:\\Windows"
    fi
    mkdir -p "$E/EFI/Boot"; [ -f "$E/EFI/Boot/bootx64.efi" ] || cp "$dst/bootmgfw.efi" "$E/EFI/Boot/bootx64.efi"
    if ! efibootmgr 2>/dev/null | grep -q "Windows Boot Manager"; then
      local disk part; disk=/dev/$(lsblk -no PKNAME "$ESPDEV"); part=$(cat "/sys/class/block/$(basename "$ESPDEV")/partition")
      efibootmgr -c -d "$disk" -p "$part" -L "Windows Boot Manager" -l '\EFI\Microsoft\Boot\bootmgfw.efi' >>"$LOG" 2>&1 \
        && say "Added Windows back to this PC's start-up list." || say "Couldn't add Windows to the start-up list; it will still start from the fallback."
    fi
    say "$(date +%H:%M:%S) FIXED Windows' start-up files were refreshed from Windows' own copy (old ones saved; undo puts them back)."
  else
    say "This PC starts the older (BIOS) way. Its start-up code can only be rewritten safely by Windows:"
    say "on the Windows recovery screen: Troubleshoot > Advanced > Command Prompt, then: bootrec /fixmbr and bootrec /fixboot"
  fi
  close_windows
}

# ---------- 2. undo a half-installed update ----------
undo_updates() {
  open_windows_rw || return 1
  local p="$W/Windows/WinSxS/pending.xml"
  if [ -f "$p" ]; then backup "$p" || { close_windows; return 1; }
    mv "$p" "$p.unbrick-$STAMP" && [ ! -e "$p" ] || { say "The half-installed update could not be stopped (the Windows disk can't be written to)."; close_windows; return 1; }
    say "$(date +%H:%M:%S) FIXED a half-installed Windows update was stopped (it can be tried again from Windows Update)."
  else say "No half-installed update is waiting. If an update that DID install broke Windows, use Uninstall Updates on the Windows recovery screen."; fi
  close_windows
}

# ---------- 3. switch off a driver that came in recently ----------
reg_start() {  # $1 hive, $2 service, $3 value -> set Start, in the settings Windows is really using
  local cs; cs=$(hivexget "$1" '\Select' Current 2>>"$LOG" | tr -d '\0\r'); case $cs in ''|*[!0-9]*) cs=1;; esac
  cs=$(printf 'ControlSet%03d' "$cs")
  [ -n "$(hivexget "$1" "\\$cs\\Services\\$2" Start 2>>"$LOG")" ] || return 1   # not known under this name: writing it would do nothing
  printf 'Windows Registry Editor Version 5.00\n\n[HKEY_LOCAL_MACHINE\\SYSTEM\\%s\\Services\\%s]\n"Start"=dword:%08x\n' "$cs" "$2" "$3" > /tmp/ub.reg
  hivexregedit --merge --prefix 'HKEY_LOCAL_MACHINE\SYSTEM' "$1" /tmp/ub.reg >>"$LOG" 2>&1 || return 1
  [ "$(hivexget "$1" "\\$cs\\Services\\$2" Start 2>>"$LOG" | tr -d '\0\r')" = "$3" ]
}
drivers() {
  open_windows_rw || return 1
  local hive="$W/Windows/System32/config/SYSTEM" d=$W/Windows/System32/drivers list=() n=0 f name
  while IFS= read -r f; do name=$(basename "$f" .sys); case "$(echo "$name" | tr 'A-Z' 'a-z')" in disk|partmgr|volmgr|volmgrx|volume|mountmgr|classpnp|fvevol|spaceport|ntfs|storport|stornvme|storahci|iastor*|vmd|i8042prt|kbdclass|mouclass|hidclass|hidusb|kbdhid|mouhid|usbhub*|usbxhci|usbccgp|ucx01000|pci|acpi|acpiex|volsnap|fltmgr|fileinfo|wof|clfs|cng|ksecdd|ksecpkg|ndis|netio|tcpip|wdf01000|wdfldr|vdrvroot|pdc|werkernel|msrpc|tm|fs_rec|rdyboost|mup|iorate|intelppm|dxgkrnl) continue;; esac   # Windows can't start without these
    list+=("$name"); n=$((n+1)); say "$n) $name  (added $(date -r "$f" '+%d %b %H:%M'))"; done < <(find "$d" -maxdepth 1 -iname '*.sys' -mtime -3 2>/dev/null | sort)
  if [ $n = 0 ]; then say "No drivers were added in the last 3 days."; close_windows; return 0; fi
  printf '  Type the number of the driver to switch off (Enter = none): '; read -r k
  if [[ "$k" =~ ^[0-9]+$ ]] && [ "$k" -ge 1 ] && [ "$k" -le $n ]; then
    name=${list[$((k-1))]}; backup "$hive" || { close_windows; return 1; }
    if reg_start "$hive" "$name" 4; then echo "driver $name" >> "$UNDO/$STAMP/files.txt"; say "$(date +%H:%M:%S) FIXED the driver $name won't load at start-up (undo switches it back on)."
    else cp "$UNDO/$STAMP/$(echo "$hive" | sed 's#^/##; s#/#__#g')" "$hive" && rm -rf "${UNDO:?}/$STAMP"
      say "Couldn't switch off $name: Windows doesn't list a driver under that name. Nothing was changed."; fi
  fi
  close_windows
}

# ---------- 4. Safe Mode on/off (Windows' start-up settings, BCD) ----------
safemode() {  # $1 on|off
  open_windows_rw || return 1
  find_esp || { say "Windows' start-up partition wasn't found, so Safe Mode can't be switched from here."; close_windows; return 1; }
  local bcd="$E/EFI/Microsoft/Boot/BCD" def
  [ -f "$bcd" ] || { say "Windows' start-up settings (BCD) weren't found."; close_windows; return 1; }
  def=$(hivexget "$bcd" "\\Objects\\$BOOTMGR\\Elements\\23000003" Element 2>>"$LOG" | tr -d '\0\r')
  [ -n "$def" ] || { say "Couldn't find which Windows starts by default; nothing was changed."; close_windows; return 1; }
  backup "$bcd" || { close_windows; return 1; }
  if [ "$1" = on ]; then
    printf 'Windows Registry Editor Version 5.00\n\n[HKEY_LOCAL_MACHINE\\BCD\\Objects\\%s\\Elements\\25000080]\n"Element"=hex(3):00,00,00,00,00,00,00,00\n' "$def" > /tmp/ub.reg
  else
    printf 'Windows Registry Editor Version 5.00\n\n[-HKEY_LOCAL_MACHINE\\BCD\\Objects\\%s\\Elements\\25000080]\n' "$def" > /tmp/ub.reg
  fi
  if hivexregedit --merge --prefix 'HKEY_LOCAL_MACHINE\BCD' "$bcd" /tmp/ub.reg >>"$LOG" 2>&1; then
    [ "$1" = on ] && say "$(date +%H:%M:%S) FIXED Windows will start in Safe Mode next time. Switch it off again here (or in Windows: msconfig) when done." \
                  || say "$(date +%H:%M:%S) FIXED Safe Mode is off: Windows starts normally again."
  else say "Couldn't change Windows' start-up settings; nothing was changed."; fi
  close_windows
}

# ---------- 5/6: viruses and files reuse the stick's own tools ----------
viruses() { UNBRICK_OS=windows MODE=auto NOREBOOT=1 HANDSFREE=0 STICK="$STICK" bash "$STICK/ScanAndFix/offline-repair.sh"; }
files() {
  find_windows || return 1; mkdir -p "$W"; ntfs-3g -o ro "$WINDEV" "$W" || { say "Couldn't open the Windows disk."; return 1; }
  # every folder on the disk except Windows' own (those can be reinstalled and would fill the copy)
  local f rc from=()
  for f in "$W"/*/; do f=${f%/}; [ -d "$f" ] && [ ! -L "$f" ] || continue
    case "$(basename "$f" | tr 'A-Z' 'a-z')" in windows|"program files"*|programdata|recovery|perflogs|"system volume information"|"documents and settings"|config.msi|msocache|intel|amd|nvidia) continue;; esac
    from+=(--from "$f"); done
  if [ ${#from[@]} = 0 ]; then say "WARNING no folders with your files were found on the Windows disk, so nothing was copied."; close_windows; return 1; fi
  python3 "$STICK/ScanAndFix/diskguard.py" grab "${from[@]}" 2>>"$LOG"; rc=$?
  close_windows
  [ $rc = 0 ] || { say "WARNING your files were not all copied (see above). Nothing on the Windows disk was changed."; return 1; }
}

# ---------- undo the newest change ----------
undo() {
  local last="" d f saved bad=""
  open_windows_rw || { say "Nothing was undone."; return 1; }
  # the stick may have been used on several computers: only undo a change made on THIS Windows (and never an undone one)
  for d in $(ls -1 "$UNDO" 2>/dev/null | grep -E '^[0-9]{8}-[0-9]{6}$' | sort -r); do
    [ -s "$UNDO/$d/files.txt" ] || continue
    [ ! -s "$UNDO/$d/windows-disk.txt" ] || [ "$(cat "$UNDO/$d/windows-disk.txt")" = "$(win_id)" ] || continue
    last=$d; break
  done
  [ -n "$last" ] || { say "Nothing to undo on this computer."; close_windows; return 0; }
  if grep -q "^$E/" "$UNDO/$last/files.txt" && ! find_esp; then say "Windows' start-up partition wasn't found, so nothing was undone."; close_windows; return 1; fi
  while IFS= read -r f; do
    case "$f" in driver\ *) continue;; "$W"/*|"$E"/*) ;; *) continue;; esac
    saved="$UNDO/$last/$(echo "$f" | sed 's#^/##; s#/#__#g')"
    if [ ! -e "$saved" ]; then say "The saved copy of ${f##*/} is missing."; bad=1; continue; fi
    # the current one is only let go once the old one is safely back
    rm -rf "$f.unbrick-now"; { [ ! -e "$f" ] || mv "$f" "$f.unbrick-now"; } && cp -r --preserve=timestamps "$saved" "$f" && diff -rq "$saved" "$f" >/dev/null \
      && { rm -rf "$f.unbrick-now"; say "put back: ${f#$W}"; } \
      || { [ -e "$f.unbrick-now" ] && rm -rf "$f" && mv "$f.unbrick-now" "$f"; bad=1; say "Couldn't put back ${f##*/}; it was left as it is."; }
  done < "$UNDO/$last/files.txt"
  if [ -n "$bad" ]; then close_windows; say "WARNING the last change could not be undone completely. The saved copies are still on the stick."; return 1; fi
  mv "$UNDO/$last" "$UNDO/undone-$last"; close_windows; say "$(date +%H:%M:%S) FIXED the last Windows Recover change was undone."
}

menu() {
  while true; do
    local c
    c=$(whiptail --title " Windows Recover " --menu "Repairs Windows from outside. Everything is backed up first and can be undone." 20 74 9 \
      1 "Fix Windows start-up (won't start, start-up files missing)" \
      2 "Stop a half-installed update" \
      3 "Switch off a driver that came in recently" \
      4 "Start Windows in Safe Mode next time" \
      5 "Switch Safe Mode off again" \
      6 "Find and lock away viruses" \
      7 "Copy my files off" \
      8 "Undo the last change" \
      9 "Back" 2>&1 >/dev/tty) || return
    clear; echo
    case $c in 1) fix_startup;; 2) undo_updates;; 3) drivers;; 4) safemode on;; 5) safemode off;; 6) viruses;; 7) files;; 8) undo;; *) return;; esac
    echo; read -r -s -n 1 -p "  Press any key to go back." _; echo
  done
}

[ "$(id -u)" = 0 ] || { echo "  Windows Recover must run as the rescue system's administrator."; exit 1; }
case "${1:-menu}" in
  startup) fix_startup;; updates) undo_updates;; drivers) drivers;; safemode-on) safemode on;; safemode-off) safemode off;;
  viruses) viruses;; files) files;; undo) undo;; *) menu;;
esac
