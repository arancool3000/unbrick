#!/bin/bash
# Portable smartctl (smartmontools) for the stick, so Unbrick can ask any drive how healthy it is.
#   bash build-smartmontools.sh <download dir> <stick Tools dir>
# Puts (about 7.5 MB in all):
#   Tools/Windows/smartmontools/bin/smartctl.exe        official Windows build (64-bit)
#   Tools/Mac/smartmontools/bin/smartctl                official Mac build (Intel + Apple silicon)
#   Tools/Linux/smartmontools/<arch>/smartctl           built here from the official source, fully static, so it
#                                                       runs on any Linux / Raspberry Pi OS of that architecture
# The downloads are checked against fixed SHA-256 fingerprints. Linux builds need a C++ compiler; other
# architectures are built only if their cross compiler is installed (Debian/Ubuntu: g++-x86-64-linux-gnu,
# g++-aarch64-linux-gnu, g++-arm-linux-gnueabihf). Needs 7z (package 7zip or p7zip-full) and cpio.
set -euo pipefail
DL=${1:?download dir}; T=${2:?Tools dir}
V=7.5; BASE=https://github.com/smartmontools/smartmontools/releases/download/RELEASE_7_5
SUM_SRC=690b83ca331378da9ea0d9d61008c4b22dde391387b9bbad7f29387f2595f76e
SUM_WIN=896337fcc253220614cf8cdbd5cf2321c5aa326a37a04160a672a281e6104c70
SUM_MAC=4aa176c161612488f3db053fdf3eee47bbc5178c8fe46afb2002d8dbdf563cc5
mkdir -p "$DL"
fetch() {   # file, sha256
  local f="$DL/$1"
  [ -s "$f" ] || { echo "downloading $1"; curl -fL --retry 3 -o "$f.part" "$BASE/$1" && mv "$f.part" "$f"; }
  echo "$2  $f" | sha256sum -c --quiet - || { echo "$1 doesn't match its fingerprint: deleted, run again"; rm -f "$f"; exit 1; }
}
SZ=7z; command -v 7z >/dev/null || SZ=7zz
command -v "$SZ" >/dev/null || { echo "smartmontools: needs 7z (apt install 7zip)"; exit 1; }
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT

# ---- Windows: the official installer is an NSIS archive; take the 64-bit smartctl.exe out of it
fetch smartmontools-$V.win32-setup.exe $SUM_WIN
mkdir -p "$T/Windows/smartmontools/bin"
"$SZ" e -y -o"$W/win" "$DL/smartmontools-$V.win32-setup.exe" bin/smartctl.exe doc/COPYING.txt >/dev/null
cp "$W/win/smartctl.exe" "$T/Windows/smartmontools/bin/"; cp "$W/win/COPYING.txt" "$T/Windows/smartmontools/"

# ---- Mac: dmg -> installer package -> Payload (cpio) -> usr/local/sbin/smartctl (universal binary)
fetch smartmontools-$V.dmg $SUM_MAC
mkdir -p "$W/mac" "$W/mac/root" "$T/Mac/smartmontools/bin"
(cd "$W/mac" && "$SZ" x -y "$DL/smartmontools-$V.dmg" >/dev/null)
ISO=$(find "$W/mac" -maxdepth 1 -type f ! -name '*.html' ! -name '*.pkg' | head -1)
[ -n "$ISO" ] && (cd "$W/mac" && "$SZ" x -y "$ISO" >/dev/null 2>&1 || true)
PKG=$(find "$W/mac" -name '*.pkg' | head -1)
(cd "$W/mac" && "$SZ" x -y "$PKG" >/dev/null)
if [ -f "$W/mac/Payload~" ]; then (cd "$W/mac/root" && cpio -id --quiet < "$W/mac/Payload~")
else (cd "$W/mac/root" && gzip -dc "$W/mac/Payload" | cpio -id --quiet); fi
cp "$W/mac/root/usr/local/sbin/smartctl" "$T/Mac/smartmontools/bin/"; chmod 755 "$T/Mac/smartmontools/bin/smartctl"
cp "$W/mac/root/usr/local/share/doc/smartmontools/COPYING" "$T/Mac/smartmontools/COPYING.txt"

# ---- Linux / Raspberry Pi: static builds from the official source
fetch smartmontools-$V.tar.gz $SUM_SRC
built=""
for a in x86_64 aarch64 armhf; do
  case $a in armhf) tri=arm-linux-gnueabihf;; *) tri=$a-linux-gnu;; esac
  if [ "$a" = "$(uname -m)" ] && command -v g++ >/dev/null; then CXX=g++; CC=gcc; STRIP=strip; HOST=""
  elif command -v $tri-g++ >/dev/null; then CXX=$tri-g++; CC=$tri-gcc; STRIP=$tri-strip; HOST="--host=$tri"
  else echo "smartmontools: no compiler for $a here, skipping it"; continue; fi
  b="$W/linux-$a"; mkdir -p "$b"; tar -xzf "$DL/smartmontools-$V.tar.gz" -C "$b"
  ( cd "$b/smartmontools-$V" &&
    ./configure $HOST CC=$CC CXX=$CXX LDFLAGS="-static" CXXFLAGS="-O2" --without-libcap-ng --without-selinux \
      --without-libsystemd --without-systemdsystemunitdir --without-nvme-devicescan >"$b/configure.log" 2>&1 &&
    make -j"$(nproc 2>/dev/null || echo 2)" smartctl >"$b/make.log" 2>&1 ) || { echo "smartmontools: the $a build failed (see $b/make.log)"; continue; }
  mkdir -p "$T/Linux/smartmontools/$a"
  cp "$b/smartmontools-$V/smartctl" "$T/Linux/smartmontools/$a/"; $STRIP "$T/Linux/smartmontools/$a/smartctl" 2>/dev/null || true
  cp "$b/smartmontools-$V/COPYING" "$T/Linux/smartmontools/COPYING.txt"
  built="$built $a"
done
echo "smartmontools $V: Windows, Mac, Linux:${built:- none} ($(du -sch "$T"/*/smartmontools 2>/dev/null | tail -1 | cut -f1))"
