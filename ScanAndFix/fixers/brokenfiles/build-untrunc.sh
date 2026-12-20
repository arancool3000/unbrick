#!/bin/bash
# Build untrunc (repairs MP4/MOV videos whose recording stopped suddenly) for Linux / Raspberry Pi,
# from its official source, with a pinned FFmpeg from ffmpeg.org. Both downloads are checked against the
# SHA-256 fingerprints below before anything is built.
#
#   bash build-untrunc.sh [STICK_FOLDER]        result: STICK/Tools/Linux/untrunc/<arch>/untrunc
#
# Needs: a C/C++ compiler, make, curl or wget (Debian/Ubuntu/Raspberry Pi OS: sudo apt install g++ make curl).
# Takes 10-30 minutes (it builds the parts of FFmpeg that untrunc uses). Adds about 10 MB per architecture.
# Mac: brew install ffmpeg yasm, then build untrunc as its README says (untrunc has no official Mac binary).
# Windows: official builds at https://github.com/anthwlock/untrunc/releases (put untrunc.exe and its DLLs in
# Tools/Windows/untrunc/).
# Bash 3.2 compatible.
set -u

UNTRUNC_COMMIT=80844ce6412488331c51c1a831cb6ca0ee073dde      # anthwlock/untrunc "latest", 2 Dec 2026
UNTRUNC_SHA256=7c836a795778e520050908c54fda6574994a40a5fc7a60c8f71d044f1c64d1e1
FF_VER=7.1
FF_SHA256=40973d44970dbc83ef302b0609f2e74982be2d85916dd2ee7472d30678a7abe6

HERE=$(cd "$(dirname "$0")" && pwd)
STICK=${1:-$(cd "$HERE/../../.." && pwd)}
WORK=${UNTRUNC_WORK:-$STICK/downloads/untrunc-build}
LOG=$WORK/build.log

say() { echo "$*"; }
fail() { say "untrunc was not built: $*"; [ -f "$LOG" ] && say "(details for a helper: $LOG)"; exit 1; }

case $(uname -m) in
  x86_64|amd64) ARCH=x86_64;;
  aarch64|arm64) ARCH=arm64;;
  armv7l|armv6l) ARCH=armhf;;
  *) ARCH=$(uname -m);;
esac
[ "$(uname)" = Linux ] || fail "this script builds the Linux version; on a Mac see the notes at the top of this file."
for t in make tar; do command -v $t >/dev/null 2>&1 || fail "the '$t' program is missing (sudo apt install $t)."; done
command -v g++ >/dev/null 2>&1 || command -v c++ >/dev/null 2>&1 || fail "a C++ compiler is missing (sudo apt install g++)."
command -v xz >/dev/null 2>&1 || tar --help 2>/dev/null | grep -q xz || fail "xz support is missing (sudo apt install xz-utils)."

mkdir -p "$WORK" 2>/dev/null || fail "can't create the work folder $WORK."
: > "$LOG" 2>/dev/null || fail "can't write in $WORK."
mkdir -p "$WORK/tmp" && export TMPDIR="$WORK/tmp"     # the compiler's scratch files: /tmp is often small

sha() { if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi; }
fetch() {   # fetch <url> <file> <sha256>
  if [ -s "$2" ] && [ "$(sha "$2")" = "$3" ]; then return 0; fi
  say "downloading $(basename "$2") from its official site..."
  rm -f "$2.tmp"
  if command -v curl >/dev/null 2>&1; then curl -fsSL --retry 3 -o "$2.tmp" "$1" >>"$LOG" 2>&1
  elif command -v wget >/dev/null 2>&1; then wget -q -O "$2.tmp" "$1" >>"$LOG" 2>&1
  else fail "curl or wget is needed to download the source."; fi
  [ -s "$2.tmp" ] || fail "the download of $(basename "$2") didn't work (is this computer online?)."
  got=$(sha "$2.tmp")
  if [ "$got" != "$3" ]; then
    mv "$2.tmp" "$2.rejected"
    fail "$(basename "$2") did not match its expected fingerprint, so it was not used (kept as $(basename "$2").rejected)."
  fi
  mv "$2.tmp" "$2"
}

fetch "https://github.com/anthwlock/untrunc/archive/$UNTRUNC_COMMIT.tar.gz" "$WORK/untrunc.tar.gz" "$UNTRUNC_SHA256"
fetch "https://ffmpeg.org/releases/ffmpeg-$FF_VER.tar.xz" "$WORK/ffmpeg-$FF_VER.tar.xz" "$FF_SHA256"
say "both downloads match their fingerprints."

SRC=$WORK/untrunc-$UNTRUNC_COMMIT
if [ ! -f "$SRC/Makefile" ]; then
  tar -xzf "$WORK/untrunc.tar.gz" -C "$WORK" >>"$LOG" 2>&1 || fail "the untrunc source could not be unpacked."
fi
FFD=$SRC/ffmpeg-$FF_VER
if [ ! -f "$FFD/configure" ]; then
  tar -xJf "$WORK/ffmpeg-$FF_VER.tar.xz" -C "$SRC" >>"$LOG" 2>&1 || fail "the FFmpeg source could not be unpacked."
fi

# the same FFmpeg options untrunc's own Makefile uses (only decoders and demuxers; no network, no devices)
FLAGS="--disable-doc --disable-everything --enable-decoders --enable-parser=hevc --disable-vdpau --enable-demuxers
 --enable-protocol=file --disable-avdevice --disable-swresample --disable-swscale --disable-avfilter --disable-xlib
 --disable-vaapi --disable-zlib --disable-bzlib --disable-lzma --disable-audiotoolbox --disable-videotoolbox
 --disable-postproc --disable-libdrm --disable-programs --disable-autodetect"
if [ "$ARCH" = x86_64 ] && ! command -v nasm >/dev/null 2>&1; then
  FLAGS="$FLAGS --disable-x86asm"      # slower decoding, same results; install nasm for the fast version
fi
MEMK0=$(awk '/MemAvailable/ {print $2}' /proc/meminfo 2>/dev/null)
if [ -n "$MEMK0" ] && [ "$MEMK0" -lt 2097152 ]; then
  FLAGS="$FLAGS --optflags=-O1"      # under 2 GB free: lighter optimisation, or the compiler runs out of memory
fi
JOBS=$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 1)
MEMK=$(awk '/MemAvailable/ {print $2}' /proc/meminfo 2>/dev/null)
if [ -n "$MEMK" ]; then          # about 1 GB of free memory per compile job, or the build gets killed
  MAXJ=$((MEMK / 1048576)); [ "$MAXJ" -lt 1 ] && MAXJ=1; [ "$JOBS" -gt "$MAXJ" ] && JOBS=$MAXJ
fi
if [ ! -f "$FFD/libavcodec/libavcodec.a" ]; then
  say "building the FFmpeg parts untrunc needs (this is the slow part)..."
  if [ ! -f "$FFD/ffbuild/config.mak" ]; then
    (cd "$FFD" && ./configure $FLAGS) >>"$LOG" 2>&1 || { rm -f "$FFD/ffbuild/config.mak"; fail "FFmpeg could not be configured on this system."; }
  fi
  make -C "$FFD" -j"$JOBS" >>"$LOG" 2>&1 || fail "FFmpeg did not compile (if the computer ran out of memory, close other programs and run this again: it continues where it stopped)."
fi
say "building untrunc..."
make -C "$SRC" FF_VER=$FF_VER IS_RELEASE=1 -j"$JOBS" untrunc >>"$LOG" 2>&1 || fail "untrunc did not compile."
DEST=$STICK/Tools/Linux/untrunc/$ARCH
mkdir -p "$DEST" || fail "can't write to $DEST."
cp "$SRC/untrunc" "$DEST/untrunc" && chmod 755 "$DEST/untrunc" || fail "can't copy the result to $DEST."
"$DEST/untrunc" -V >>"$LOG" 2>&1
printf 'untrunc %s (FFmpeg %s), built %s from https://github.com/anthwlock/untrunc\nsha256 %s\n' \
  "$UNTRUNC_COMMIT" "$FF_VER" "$(date -u +%Y-%m-%d)" "$(sha "$DEST/untrunc")" > "$DEST/VERSION.txt"
cp "$SRC/COPYING" "$DEST/COPYING.txt" 2>/dev/null
say "untrunc is ready: $DEST/untrunc ($(du -k "$DEST/untrunc" | cut -f1) KB). Licence: GPL-2.0, see COPYING.txt."
