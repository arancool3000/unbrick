#!/bin/bash
# Virus scanner for older Intel Macs (macOS 10.15 Catalina and 11 Big Sur, e.g. 2013-2015 MacBooks).
#   .github/scripts/mac-clamav-legacy.sh [OUT] [DOWNLOADS]     default: Tools/Mac/clamav-legacy  downloads
#
# The scanner in Tools/Mac/clamav is built for macOS 14.8 and newer, and older Macs refuse to start it.
# This unpacks official ClamAV Mac packages, newest long-term release first, and keeps the first one whose
# Intel half runs on macOS 10.15 and can find its own libraries when run from the stick. If none qualifies it
# leaves nothing behind and the Mac scan says, in plain words, how else to scan that Mac.
# Needs a Mac (pkgutil, install_name_tool, codesign) and python3 for the check; elsewhere it says so and stops.
#
# Checked December 2026: NO official ClamAV Mac package runs on 10.15. 1.0.0-1.0.6 and 1.2.0-1.4.0 need 11.3,
# 1.0.7-1.0.9 and 1.4.1-1.4.4 need 14.5-14.8. So with the default limit this builds nothing, and older Macs use an
# installed scanner (MacPorts) or the plain NOTE. CLAM_LEGACY="1.0.6" CLAM_LEGACY_MAX=11.3 builds a Big Sur copy,
# but those releases have known holes in their file readers (fixed in 1.0.7-1.0.9), and the scan runs as root on
# files that may be hostile, so that is not the default. On Linux there is no install_name_tool, so the programs
# can't be taught to find their libraries on the stick: it stops before downloading anything.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; ROOT="$(cd "$HERE/../.." && pwd)"
OUT=${1:-$ROOT/Tools/Mac/clamav-legacy}; DL=${2:-$ROOT/downloads}; MAX=${CLAM_LEGACY_MAX:-10.15}
VERSIONS=${CLAM_LEGACY:-"1.4.4 1.0.9"}   # 1.4 is the current long-term release; 1.0 is the older one
mkdir -p "$DL"
command -v python3 >/dev/null 2>&1 || { echo "virus scanner for older Macs: skipped (needs python3 to check it)"; exit 1; }
command -v install_name_tool >/dev/null 2>&1 || { echo "virus scanner for older Macs: skipped (it can only be prepared on a Mac)"; exit 1; }

if [ -x "$OUT/bin/clamscan" ] && python3 "$HERE/macos-min.py" --arch x86_64 --max "$MAX" --need-rpath @executable_path/../lib "$OUT" >/dev/null 2>&1; then
  echo "virus scanner for older Macs: already there"; exit 0; fi

unpack() {   # $1 package, $2 empty folder: leaves the package's files somewhere under $2
  if command -v pkgutil >/dev/null 2>&1; then pkgutil --expand-full "$1" "$2/x" >/dev/null 2>&1; return; fi
  command -v bsdtar >/dev/null 2>&1 || { echo "  (needs bsdtar: apt install libarchive-tools)"; return 1; }
  bsdtar -xf "$1" -C "$2" 2>/dev/null || return 1
  find "$2" -name Payload -type f | while IFS= read -r p; do (cd "$(dirname "$p")" && bsdtar -xf Payload 2>/dev/null); done
}

for V in $VERSIONS; do
  PKG="$DL/clamav-$V.macos.universal.pkg"
  [ -s "$PKG" ] || curl -fsSL --retry 3 -o "$PKG" \
    "https://github.com/Cisco-Talos/clamav/releases/download/clamav-$V/clamav-$V.macos.universal.pkg" 2>/dev/null \
    || { echo "  ClamAV $V for Mac: could not download"; rm -f "$PKG"; continue; }
  W=$(mktemp -d)
  if ! unpack "$PKG" "$W"; then echo "  ClamAV $V for Mac: could not unpack"; rm -rf "$W"; continue; fi
  SCAN=$(find "$W" -type f -path '*/bin/clamscan' | head -1)
  [ -n "$SCAN" ] || { echo "  ClamAV $V for Mac: no scanner inside"; rm -rf "$W"; continue; }
  # the package keeps its libraries in a separate part (…-libraries.pkg), not beside bin/
  LIBC=$(find "$W" -type f -name 'libclamav.*.dylib' | head -1)
  [ -n "$LIBC" ] || { echo "  ClamAV $V for Mac: no libraries inside"; rm -rf "$W"; continue; }
  SRC=$(dirname "$(dirname "$SCAN")"); LIB=$(dirname "$LIBC"); NEW="$W/out"; mkdir -p "$NEW/bin" "$NEW/lib" "$NEW/etc"
  # keep only what a scan runs: the scanner, the updater, and their libraries under the names the programs ask for
  # (libclamav.11.dylib). A USB stick can't hold links, so each is a real copy; the long-name file is copied only
  # when there is no short name for it, so nothing is on the stick twice.
  cp -L "$SRC/bin/clamscan" "$SRC/bin/freshclam" "$NEW/bin/" 2>/dev/null
  for f in "$LIB"/*.dylib; do n=$(basename "$f")
    case $n in
      *.[0-9]*.[0-9]*.dylib) short=$(echo "$n" | sed -E 's/^(.*[^0-9.][.][0-9]+)(\.[0-9]+)+\.dylib$/\1.dylib/')
                             [ "$short" != "$n" ] && [ -e "$LIB/$short" ] || cp -L "$f" "$NEW/lib/";;
      *.[0-9]*.dylib) cp -L "$f" "$NEW/lib/";;
    esac
  done
  for c in "$SRC/etc/certs" "$LIB/../etc/certs"; do [ -d "$c" ] && { cp -RL "$c" "$NEW/etc/"; break; }; done
  # on a Mac, teach the programs to look for their libraries beside themselves, and not in /usr/local/clamav/lib,
  # where another ClamAV installed on that Mac could hand them the wrong libraries
  if command -v install_name_tool >/dev/null 2>&1; then
    for b in "$NEW"/bin/*; do
      for r in $(otool -l "$b" 2>/dev/null | awk '/cmd LC_RPATH/{getline; getline; print $2}' | sort -u); do
        case $r in @*) ;; *) install_name_tool -delete_rpath "$r" "$b" 2>/dev/null;; esac
      done
      otool -l "$b" 2>/dev/null | grep -q '@executable_path/../lib' || install_name_tool -add_rpath @executable_path/../lib "$b" 2>/dev/null
      codesign -f -s - "$b" 2>/dev/null
    done
  fi
  if python3 "$HERE/macos-min.py" --arch x86_64 --max "$MAX" --need-rpath @executable_path/../lib "$NEW"; then
    rm -rf "$OUT"; mkdir -p "$(dirname "$OUT")"; mv "$NEW" "$OUT"; rm -rf "$W"
    echo "virus scanner for older Macs: ClamAV $V ($(du -sh "$OUT" | cut -f1)) in ${OUT#"$ROOT"/}"; exit 0
  fi
  echo "  ClamAV $V for Mac: would not run from the stick on macOS $MAX (above), trying an older release"; rm -rf "$W"
done
echo "virus scanner for older Macs: none of ClamAV $VERSIONS could be set up to run from the stick on macOS $MAX. The Mac scan will say how else to scan."
exit 1
