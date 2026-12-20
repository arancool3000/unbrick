#!/bin/bash
# Build a repair-stick in one of three sizes.
#   ./build.sh [16|32|64]                 download everything for that size into ./downloads
#   sudo ./build.sh [16|32|64] /dev/sdX   ...then WIPE /dev/sdX and build the stick (Linux, as root)
#   WIN_ISO=~/Win11.iso sudo ./build.sh 32 /dev/sdX   also add a Windows install image you downloaded
#   sudo GPT=1 ./build.sh 16 /dev/sdX   GPT partition style (try it if an old Mac's Option-key menu shows no "EFI Boot")
#
#  16 GB  (~8 GB used)  covers almost everything: both rescue systems, RAM test, disk imaging,
#                       antivirus, phone tools, Pi reflash image, and a small offline AI.
#  32 GB  (~11 GB + your Windows image)  adds a stronger offline AI and room for a Windows 11 image
#                       (offline DISM repair and reinstall) plus essential driver packs.
#  64 GB  adds room for the full offline driver library and iPhone firmware.
set -euo pipefail
cd "$(dirname "$0")"
SIZE=${1:-16}; DEV=${2:-}
case $SIZE in 16|32|64) ;; *) echo "Size must be 16, 32 or 64"; exit 1;; esac
VENTOY=1.1.19; CLAM=1.5.5; SYSRESC=13.04; MEMTEST=9.20; RZ=2.6.2; LLAMA=b13535
DL=downloads; mkdir -p "$DL"
get() { local f="$DL/${2:-$(basename "$1")}"; [ -s "$f" ] || { echo "downloading $(basename "$f")"; curl -fL --retry 3 -o "$f" "$1"; }; }

# ---- every size ----
APP=v0.1.0   # the Unbrick app itself (built by .github/workflows/app.yml)
get https://github.com/arancool3000/unbrick/releases/download/$APP/Unbrick.exe
get https://github.com/arancool3000/unbrick/releases/download/$APP/Unbrick-Mac.zip
get https://github.com/arancool3000/unbrick/releases/download/$APP/Unbrick-mac-intel.zip \
  || echo "  (no app for older Intel Macs in release $APP yet; those Macs can use ScanAndFix/Start Here (Mac).command)"
get https://github.com/ventoy/Ventoy/releases/download/v$VENTOY/ventoy-$VENTOY-linux.tar.gz
get https://github.com/ventoy/Ventoy/releases/download/v$VENTOY/ventoy-$VENTOY-windows.zip
get https://www.hirensbootcd.org/files/HBCD_PE_x64.iso                                  # Windows rescue desktop (~3 GB)
get https://fastly-cdn.system-rescue.org/releases/$SYSRESC/systemrescue-$SYSRESC-amd64.iso  # Linux rescue (~1.2 GB)
get https://memtest.org/download/v$MEMTEST/mt86plus_${MEMTEST}_x86_64.iso.zip           # RAM test
get https://github.com/rescuezilla/rescuezilla/releases/download/$RZ/rescuezilla-$RZ-64bit.noble.iso  # disk imaging (~1.6 GB)
get https://github.com/Cisco-Talos/clamav/releases/download/clamav-$CLAM/clamav-$CLAM.win.x64.zip
get https://github.com/Cisco-Talos/clamav/releases/download/clamav-$CLAM/clamav-$CLAM.macos.universal.pkg
for a in x86_64 aarch64; do get https://github.com/Cisco-Talos/clamav/releases/download/clamav-$CLAM/clamav-$CLAM.linux.$a.deb; done
get https://www.cgsecurity.org/testdisk-7.2.win64.zip
get https://www.7-zip.org/a/7zr.exe
for os in windows linux darwin; do get https://dl.google.com/android/repository/platform-tools-latest-$os.zip; done
get https://downloads.raspberrypi.com/raspios_lite_arm64_latest raspios_lite_arm64.img.xz   # reflash a dead Pi card
get https://www.python.org/ftp/python/3.13.11/python-3.13.11-embed-amd64.zip                  # runs the GUI on Windows
get https://www.glenn.delahoy.com/downloads/sdio/SDIO_Update.zip                          # Windows driver installer
for b in win-cpu-x64.zip ubuntu-x64.tar.gz ubuntu-arm64.tar.gz macos-arm64.tar.gz; do
  get https://github.com/ggml-org/llama.cpp/releases/download/$LLAMA/llama-$LLAMA-bin-$b; done   # offline AI runner
get https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf  # offline AI (1.1 GB)
# ---- 32 GB and up ----
if [ "$SIZE" -ge 32 ]; then
  get https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/qwen2.5-3b-instruct-q4_k_m.gguf     # stronger offline AI (2.1 GB)
fi
# the Mac virus scanner in Tools/Mac/clamav needs macOS 14.8+; older Intel Macs (10.15, 11) get ClamAV built from source
# for them by .github/workflows/clamav-legacy.yml, checked and unpacked into Tools/Mac/clamav-legacy (copied onto the stick)
get https://github.com/arancool3000/unbrick/releases/download/$APP/clamav-legacy-macos-x86_64.tar.gz \
  || echo "  (no virus scanner for older Intel Macs in release $APP yet; it comes from .github/workflows/clamav-legacy.yml)"
bash .github/scripts/mac-clamav-legacy.sh "$PWD/Tools/Mac/clamav-legacy" "$PWD/$DL" || true
if command -v freshclam >/dev/null; then
  mkdir -p Tools/clamav-db
  printf 'DatabaseDirectory %s\nDatabaseMirror database.clamav.net\n' "$PWD/Tools/clamav-db" > "$DL/freshclam.conf"
  freshclam --config-file="$DL/freshclam.conf" || echo "virus definitions: update failed, try again later"
fi
echo "Downloads for the $SIZE GB stick: $(du -sh "$DL" | cut -f1)"

[ -z "$DEV" ] && { echo "Run again with a device to build the stick: sudo ./build.sh $SIZE /dev/sdX"; exit 0; }
[ "$(id -u)" = 0 ] || { echo "Building the stick needs root: sudo ./build.sh $SIZE $DEV"; exit 1; }
[ -b "$DEV" ] || { echo "$DEV is not a disk"; exit 1; }
lsblk "$DEV"; read -r -p "EVERYTHING on $DEV will be erased. Type ERASE to continue: " ok; [ "$ok" = ERASE ] || exit 1

tar -xzf "$DL/ventoy-$VENTOY-linux.tar.gz" -C "$DL"
# "yes" dies of a broken pipe when Ventoy stops reading; that is not a failure, so judge Ventoy by its own exit code
(set +o pipefail; cd "$DL/ventoy-$VENTOY" && yes y | ./Ventoy2Disk.sh -I ${GPT:+-g} -L Unbrick "$DEV"; exit ${PIPESTATUS[1]}) || { echo "Ventoy install failed"; exit 1; }
sleep 3; MNT=$(mktemp -d); P1="${DEV}1"; [ -b "$P1" ] || P1="${DEV}p1"
mount "$P1" "$MNT" 2>/dev/null || mount.exfat-fuse "$P1" "$MNT" || { echo "cannot open the stick (install exfat-fuse)"; exit 1; }
cp "$DL"/*.iso "$MNT/"; unzip -q -o "$DL/mt86plus_${MEMTEST}_x86_64.iso.zip" -d "$MNT/"
[ -n "${WIN_ISO:-}" ] && [ -f "$WIN_ISO" ] && cp "$WIN_ISO" "$MNT/Windows-install.iso"
T="$MNT/Tools"; mkdir -p "$T"/{Windows,Mac,Linux,Pi,AI,Drivers}
unzip -q -o "$DL/clamav-$CLAM.win.x64.zip" -d "$T/Windows/clamav-tmp" && mkdir -p "$T/Windows/clamav" && mv "$T"/Windows/clamav-tmp/*/* "$T/Windows/clamav/" && rm -rf "$T/Windows/clamav-tmp"
unzip -q -o "$DL/testdisk-7.2.win64.zip" -d "$T/Windows/testdisk"; cp "$DL/7zr.exe" "$T/Windows/"
for a in x86_64 aarch64; do   # portable Linux/Pi scanners: unpack the official .deb, keep the scanner and its libraries
  x=$(mktemp -d); dpkg-deb -x "$DL/clamav-$CLAM.linux.$a.deb" "$x"; mkdir -p "$T/Linux/clamav-$a"
  # keep only what runs: the scanner, the updater, their libraries and certificates. The official package also
  # carries a 421 MB build-only archive (libclamav_rust.a), headers and docs that a scan never touches.
  mkdir -p "$T/Linux/clamav-$a/bin" "$T/Linux/clamav-$a/lib"
  cp -L "$x/usr/local/bin/clamscan" "$x/usr/local/bin/freshclam" "$T/Linux/clamav-$a/bin/"
  cp -L "$x"/usr/local/lib/*.so.* "$T/Linux/clamav-$a/lib/"; cp -RL "$x/usr/local/etc" "$T/Linux/clamav-$a/"
  S=strip; [ "$a" = "$(uname -m)" ] || S="$a-linux-gnu-strip"
  command -v "$S" >/dev/null && for f in "$T/Linux/clamav-$a"/bin/* "$T/Linux/clamav-$a"/lib/*; do "$S" --strip-unneeded "$f" 2>/dev/null; done
  rm -rf "$x"; done
# (the Mac scanner is prepared on a Mac and kept in Tools/Mac/clamav, already slimmed to 62 MB; Tools/Mac/clamav-legacy,
#  for macOS 10.15 to 14.7 on Intel, was unpacked above; the rsync below copies both)
unzip -q -o "$DL/platform-tools-latest-windows.zip" -d "$T/Windows/"; unzip -q -o "$DL/platform-tools-latest-linux.zip" -d "$T/Linux/"; unzip -q -o "$DL/platform-tools-latest-darwin.zip" -d "$T/Mac/"
unzip -q -o "$DL/python-3.13.11-embed-amd64.zip" -d "$T/Windows/python"
unzip -q -o "$DL/SDIO_Update.zip" -d "$T/Drivers/SDIO"
cp "$DL/raspios_lite_arm64.img.xz" "$T/Pi/"
for b in win-cpu-x64.zip ubuntu-x64.tar.gz ubuntu-arm64.tar.gz macos-arm64.tar.gz; do cp "$DL/llama-$LLAMA-bin-$b" "$T/AI/"; done
cp "$DL"/qwen2.5-*.gguf "$T/AI/"
rsync -a --exclude downloads --exclude .git --exclude build.sh --exclude "tests-*" --exclude .github --exclude "*.example" --exclude /ventoy ./ "$MNT/"
# hands-free repair: boot menu (8 s, SystemRescue by default) and the script SystemRescue starts by itself
bash ventoy/install-handsfree.sh "$MNT" "systemrescue-$SYSRESC-amd64.iso" || echo "hands-free repair: not set up; the stick still works by hand"
cp "$DL/Unbrick.exe" "$MNT/"; (cd "$MNT" && unzip -q -o "$OLDPWD/$DL/Unbrick-Mac.zip")
if [ -s "$DL/Unbrick-mac-intel.zip" ]; then (cd "$MNT" && unzip -q -o "$OLDPWD/$DL/Unbrick-mac-intel.zip"); fi   # "Unbrick (Intel Mac).app"
echo "$SIZE" > "$MNT/stick-size.txt"
sync; umount "$MNT"
echo "repair-stick ($SIZE GB) built on $DEV."
echo "Offline driver packs: on a Windows PC with internet, run Tools\\Drivers\\SDIO and choose 'Download $( [ "$SIZE" = 64 ] && echo all driver packs || echo network + chipset + storage packs )' to the stick."
