#!/bin/bash
# Virus scanner for older Intel Macs (macOS 10.15 Catalina and 11 Big Sur, e.g. 2013-2015 MacBooks).
#   .github/scripts/mac-clamav-legacy.sh [OUT] [DOWNLOADS]     default: Tools/Mac/clamav-legacy  downloads
#
# The scanner in Tools/Mac/clamav is built for macOS 14.8 and newer, and older Macs refuse to start it. No official
# ClamAV Mac package runs on 10.15 (checked December 2026: 1.0.0-1.0.6 and 1.2.0-1.4.0 need 11.3, later ones
# 14.5-14.8), and the ones that run on 11.3 have known holes in their file readers (fixed in 1.0.7-1.0.9), which
# matters because the scan runs as root on files that may be hostile.
#
# So .github/workflows/clamav-legacy.yml builds the current ClamAV itself, from Cisco Talos' signed source, for
# Intel Macs on macOS 10.15 and newer, with OpenSSL, libcurl, PCRE2, json-c and libxml2 built in and its own
# libraries found through @executable_path/../lib. Its result, clamav-legacy-macos-x86_64.tar.gz (a workflow
# artifact, and an asset of the Unbrick release that build.sh downloads), holds clamav-legacy/{bin,lib,etc/certs}.
#
# This script puts that copy into OUT:
#   1. DOWNLOADS/clamav-legacy-macos-x86_64.tar.gz is unpacked and checked with macos-min.py (it must run on 10.15
#      from wherever the stick is mounted) before it replaces OUT. Works on Linux or a Mac (tar and python3).
#   2. Only if asked, and only on a Mac: CLAM_LEGACY="1.0.6" CLAM_LEGACY_MAX=11.3 unpacks an official ClamAV Mac
#      package instead and keeps it if it runs on that macOS. That gives Big Sur a scanner with the known holes
#      above, so it is never the default.
# If neither gives a scanner it leaves OUT as it was, and on those Macs the scan says, in plain words, how else to
# scan (an installed MacPorts ClamAV is used automatically, or Target Disk Mode; see Guide/Old-Mac.md).
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; ROOT="$(cd "$HERE/../.." && pwd)"
OUT=${1:-$ROOT/Tools/Mac/clamav-legacy}; DL=${2:-$ROOT/downloads}; MAX=${CLAM_LEGACY_MAX:-10.15}
TGZ="$DL/clamav-legacy-macos-x86_64.tar.gz"
mkdir -p "$DL"
command -v python3 >/dev/null 2>&1 || { echo "virus scanner for older Macs: skipped (needs python3 to check it)"; exit 1; }
check() { python3 "$HERE/macos-min.py" --arch x86_64 --max "$MAX" --need-rpath @executable_path/../lib "$@"; }

# ---- 1. the copy built from source by .github/workflows/clamav-legacy.yml ----
if [ -s "$TGZ" ]; then
  W=$(mktemp -d)
  want=$(awk 'NR==1{print $1}' "$TGZ.sha256" 2>/dev/null)
  have=$({ sha256sum "$TGZ" 2>/dev/null || shasum -a 256 "$TGZ"; } | awk '{print $1}')
  if [ -s "$TGZ.sha256" ] && [ "$want" != "$have" ]; then
    echo "  $(basename "$TGZ"): checksum does not match $(basename "$TGZ").sha256, not used"
  # everything in it must sit under clamav-legacy/: no absolute paths, no "..", no links
  elif LIST=$(tar -tzf "$TGZ" 2>/dev/null) && ! printf '%s\n' "$LIST" | grep -qvE '^clamav-legacy(/|$)' \
       && ! printf '%s\n' "$LIST" | grep -qE '(^|/)\.\.(/|$)' \
       && ! tar -tvzf "$TGZ" 2>/dev/null | grep -qE '^[lh]' \
       && tar -xzf "$TGZ" -C "$W" 2>/dev/null && [ -x "$W/clamav-legacy/bin/clamscan" ] && check "$W/clamav-legacy"; then
    rm -rf "$OUT"; mkdir -p "$(dirname "$OUT")"; mv "$W/clamav-legacy" "$OUT"; rm -rf "$W"
    V=$(sed -n '1s/^ClamAV \([0-9.]*\).*/\1/p' "$OUT/BUILD-INFO.txt" 2>/dev/null)
    echo "virus scanner for older Macs: ClamAV ${V:-(built from source)} ($(du -sh "$OUT" | awk '{print $1}')) in ${OUT#"$ROOT"/}"; exit 0
  else
    echo "  $(basename "$TGZ"): not a scanner that runs from the stick on macOS $MAX (above), not used"
  fi
  rm -rf "$W"
fi
if [ -x "$OUT/bin/clamscan" ] && check "$OUT" >/dev/null 2>&1; then echo "virus scanner for older Macs: already there"; exit 0; fi

# ---- 2. an official ClamAV Mac package, only when asked for by version ----
VERSIONS=${CLAM_LEGACY:-}
if [ -z "$VERSIONS" ]; then
  echo "virus scanner for older Macs: none yet. Put clamav-legacy-macos-x86_64.tar.gz (from .github/workflows/clamav-legacy.yml) in $DL and run this again."
  exit 1
fi
command -v install_name_tool >/dev/null 2>&1 || { echo "virus scanner for older Macs: an official package can only be prepared on a Mac"; exit 1; }

for V in $VERSIONS; do
  PKG="$DL/clamav-$V.macos.universal.pkg"
  [ -s "$PKG" ] || curl -fsSL --retry 3 -o "$PKG" \
    "https://github.com/Cisco-Talos/clamav/releases/download/clamav-$V/clamav-$V.macos.universal.pkg" 2>/dev/null \
    || { echo "  ClamAV $V for Mac: could not download"; rm -f "$PKG"; continue; }
  W=$(mktemp -d)
  if ! pkgutil --expand-full "$PKG" "$W/x" >/dev/null 2>&1; then echo "  ClamAV $V for Mac: could not unpack"; rm -rf "$W"; continue; fi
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
  # teach the programs to look for their libraries beside themselves, and not in /usr/local/clamav/lib, where
  # another ClamAV installed on that Mac could hand them the wrong libraries
  for b in "$NEW"/bin/*; do
    for r in $(otool -l "$b" 2>/dev/null | awk '/cmd LC_RPATH/{getline; getline; print $2}' | sort -u); do
      case $r in @*) ;; *) install_name_tool -delete_rpath "$r" "$b" 2>/dev/null;; esac
    done
    otool -l "$b" 2>/dev/null | grep -q '@executable_path/../lib' || install_name_tool -add_rpath @executable_path/../lib "$b" 2>/dev/null
    codesign -f -s - "$b" 2>/dev/null
  done
  if check "$NEW"; then
    rm -rf "$OUT"; mkdir -p "$(dirname "$OUT")"; mv "$NEW" "$OUT"; rm -rf "$W"
    echo "virus scanner for older Macs: official ClamAV $V package ($(du -sh "$OUT" | awk '{print $1}')) in ${OUT#"$ROOT"/}"; exit 0
  fi
  echo "  ClamAV $V for Mac: would not run from the stick on macOS $MAX (above), trying the next one"; rm -rf "$W"
done
echo "virus scanner for older Macs: none of ClamAV $VERSIONS could be set up to run from the stick on macOS $MAX. The Mac scan will say how else to scan."
exit 1
