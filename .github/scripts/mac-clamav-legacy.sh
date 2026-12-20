#!/bin/bash
# Virus scanner for older Intel Macs (macOS 10.15 Catalina and 11 Big Sur, e.g. 2013-2015 MacBooks).
#   .github/scripts/mac-clamav-legacy.sh [OUT] [DOWNLOADS]     default: Tools/Mac/clamav-legacy  downloads
#
# The scanner in Tools/Mac/clamav is built for macOS 14.8 and newer, and older Macs refuse to start it.
# This unpacks official ClamAV Mac packages, newest long-term release first, and keeps the first one whose
# Intel half runs on macOS 10.15 and can find its own libraries when run from the stick. If none qualifies it
# leaves nothing behind and the Mac scan says, in plain words, how else to scan that Mac.
# Runs on a Mac (pkgutil) or on Linux (bsdtar, from libarchive-tools). Needs python3 for the check.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; ROOT="$(cd "$HERE/../.." && pwd)"
OUT=${1:-$ROOT/Tools/Mac/clamav-legacy}; DL=${2:-$ROOT/downloads}; MAX=10.15
VERSIONS=${CLAM_LEGACY:-"1.4.4 1.0.9"}   # 1.4 is the current long-term release; 1.0 is the older one
mkdir -p "$DL"
command -v python3 >/dev/null 2>&1 || { echo "virus scanner for older Macs: skipped (needs python3 to check it)"; exit 1; }

if [ -x "$OUT/bin/clamscan" ] && python3 "$HERE/macos-min.py" --max "$MAX" "$OUT" >/dev/null 2>&1; then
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
  SRC=$(dirname "$(dirname "$SCAN")"); NEW="$W/out"; mkdir -p "$NEW/bin" "$NEW/lib" "$NEW/etc"
  # keep only what a scan runs: the scanner, the updater, their libraries (real files, not the short-name links)
  cp -L "$SRC/bin/clamscan" "$SRC/bin/freshclam" "$NEW/bin/" 2>/dev/null
  for f in "$SRC"/lib/*.dylib; do case $(basename "$f") in *.[0-9]*.dylib) cp -L "$f" "$NEW/lib/";; esac; done
  [ -d "$SRC/etc/certs" ] && cp -RL "$SRC/etc/certs" "$NEW/etc/"
  # on a Mac, a package that only looks for its libraries in /usr/local can be taught to look beside itself
  if command -v install_name_tool >/dev/null 2>&1; then
    for b in "$NEW"/bin/*; do
      otool -l "$b" 2>/dev/null | grep -q '@executable_path/../lib' && continue
      install_name_tool -add_rpath @executable_path/../lib "$b" 2>/dev/null && codesign -f -s - "$b" 2>/dev/null
    done
  fi
  if python3 "$HERE/macos-min.py" --arch x86_64 --max "$MAX" --need-rpath @executable_path/../lib "$NEW"; then
    rm -rf "$OUT"; mkdir -p "$(dirname "$OUT")"; mv "$NEW" "$OUT"; rm -rf "$W"
    echo "virus scanner for older Macs: ClamAV $V ($(du -sh "$OUT" | cut -f1)) in ${OUT#"$ROOT"/}"; exit 0
  fi
  echo "  ClamAV $V for Mac: needs a newer macOS than $MAX, trying an older release"; rm -rf "$W"
done
echo "virus scanner for older Macs: none of ClamAV $VERSIONS runs on macOS $MAX. The Mac scan will say how else to scan."
exit 1
