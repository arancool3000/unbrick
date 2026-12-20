#!/bin/bash
# Set up hands-free repair on a built Unbrick stick (called by build.sh; Linux, as root).
#   bash ventoy/install-handsfree.sh <stick root> <SystemRescue ISO file name on the stick>
# Writes onto the stick:
#   ventoy/ventoy.json                      boot menu: 8 s countdown, SystemRescue chosen by default, plain names
#   ventoy/unbrick-sysrescue-grub.cfg       SystemRescue's own menus (UEFI and old BIOS), copied from the ISO,
#   ventoy/unbrick-sysrescue-syslinux.cfg   with the first entry made to autorun Unbrick and a 3 s timeout.
#                                           Ventoy swaps them in at boot (conf_replace); the ISO is untouched.
#   autorun                                 the script SystemRescue runs (ar_source points at the stick's top)
# If the ISO's menus can't be read, the stick still boots normally; only the automatic start is left out.
HERE="$(cd "$(dirname "$0")" && pwd)"
STICK=${1:-}; ISO=${2:-}
[ -d "$STICK" ] && [ -f "$STICK/$ISO" ] || { echo "hands-free repair: usage: install-handsfree.sh <stick root> <SystemRescue ISO name>"; exit 1; }
PARAMS="ar_source=/dev/mapper/VentoyPart ar_nowait"
TITLE="Unbrick hands-free repair (SystemRescue)"
GRUB_IN=/boot/grub/grubsrcd.cfg
SYSL_IN=/sysresccd/boot/syslinux/sysresccd_sys.cfg
T=$(mktemp -d); trap 'umount "$T/iso" 2>/dev/null; rm -rf "$T"' EXIT
mkdir -p "$STICK/ventoy"

get_from_iso() {   # $1 = path inside the ISO, $2 = output file. Tries several tools, then a read-only loop mount.
  local p=${1#/}
  if command -v bsdtar >/dev/null && bsdtar -xOf "$STICK/$ISO" "$p" > "$2" 2>/dev/null && [ -s "$2" ]; then return 0; fi
  if command -v 7z >/dev/null && 7z e -so "$STICK/$ISO" "$p" > "$2" 2>/dev/null && [ -s "$2" ]; then return 0; fi
  if command -v xorriso >/dev/null && xorriso -osirrox on -indev "$STICK/$ISO" -extract "/$p" "$2" >/dev/null 2>&1 && [ -s "$2" ]; then return 0; fi
  if [ "$(id -u)" = 0 ]; then
    mkdir -p "$T/iso"; mountpoint -q "$T/iso" || mount -o loop,ro "$STICK/$ISO" "$T/iso" 2>/dev/null
    [ -s "$T/iso/$p" ] && cp "$T/iso/$p" "$2" && return 0
  fi
  return 1
}

# GRUB (UEFI): first menu entry gets the autorun options and a clear name; menu waits 3 s instead of 30.
patch_grub() {
  awk -v P="$PARAMS" -v TT="$TITLE" -v Q="'" '
    /^[ \t]*set timeout=/ && !t { sub(/timeout=[0-9]+/, "timeout=3"); t=1 }
    /^[ \t]*menuentry / && !m  { sub("menuentry +" Q "[^" Q "]*" Q, "menuentry " Q TT Q); m=1 }
    /^[ \t]*linux[ \t]/ && !l  { $0 = $0 " " P; l=1 }
    { print }' "$1"
}
# SYSLINUX (old BIOS): same for the first LABEL; TIMEOUT is in tenths of a second.
patch_syslinux() {
  awk -v P="$PARAMS" -v TT="$TITLE" '
    { print }
    /^INCLUDE / && !i { print "TIMEOUT 30"; i=1 }' "$1" |
  awk -v P="$PARAMS" -v TT="$TITLE" '
    /^MENU LABEL / && !m { $0 = "MENU LABEL " TT; m=1 }
    /^APPEND / && !a     { $0 = $0 " " P; a=1 }
    { print }'
}
ok_patch() { [ "$(grep -c -F "$PARAMS" "$1")" = 1 ]; }

CONF=yes
if get_from_iso "$GRUB_IN" "$T/g.in" && get_from_iso "$SYSL_IN" "$T/s.in"; then
  patch_grub "$T/g.in" > "$T/g.out"; patch_syslinux "$T/s.in" > "$T/s.out"
  if ok_patch "$T/g.out" && ok_patch "$T/s.out"; then
    cp "$T/g.out" "$STICK/ventoy/unbrick-sysrescue-grub.cfg"
    cp "$T/s.out" "$STICK/ventoy/unbrick-sysrescue-syslinux.cfg"
  else CONF=no; fi
else CONF=no; fi

# ventoy.json: point every SystemRescue / Rescuezilla entry at the files really on this stick
RZ=$(cd "$STICK" && ls rescuezilla-*.iso 2>/dev/null | head -1)
sed -e "s#/systemrescue-[0-9.]*-amd64\.iso#/$ISO#g" ${RZ:+-e "s#/rescuezilla-[^\"]*\.iso#/$RZ#g"} \
  "$HERE/ventoy.json" > "$T/ventoy.json"
if [ "$CONF" = no ]; then   # without the patched menus, leave Ventoy's file replacement out entirely
  python3 - "$T/ventoy.json" <<'PY' 2>/dev/null || true
import json, sys
p = sys.argv[1]; j = json.load(open(p)); j.pop("conf_replace", None)
open(p, "w").write(json.dumps(j, indent=4) + "\n")
PY
  grep -q conf_replace "$T/ventoy.json" && { echo "hands-free repair: could not set up (no python3); the stick boots normally"; exit 1; }
fi
cp "$T/ventoy.json" "$STICK/ventoy/ventoy.json"
cp "$HERE/autorun" "$STICK/autorun"

if [ "$CONF" = yes ]; then
  echo "hands-free repair: on (SystemRescue starts Unbrick by itself, 8 s after the menu appears)"
else
  echo "hands-free repair: SystemRescue's menus could not be read from $ISO; the stick boots normally,"
  echo "  and the repair can be started by hand inside SystemRescue: mount the stick, then run: bash <stick>/autorun"
fi
exit 0
