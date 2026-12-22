#!/bin/bash
# Double-click: opens the Repair Stick in your browser. Asks for the Mac's password once.
cd "$(dirname "$0")"
bash finish-stick.sh fetch --background --quiet >/dev/null 2>&1   # missing extras download in the background; repairs don't wait
# On macOS 10.15 and 11, "python3" is only a placeholder until Apple's developer tools are installed, and running it
# pops up an install box. Without a real Python, open the Unbrick app instead, or the text menu (needs nothing).
if ! command -v python3 >/dev/null || { [ "$(command -v python3)" = /usr/bin/python3 ] && ! xcode-select -p >/dev/null 2>&1; }; then
  ARM=; [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ] && ARM=1
  apps=("../Unbrick (Intel Mac).app"); zips=("../Unbrick-mac-intel.zip")   # Unbrick.app is Apple silicon only
  [ -n "$ARM" ] && apps=("../Unbrick.app" "../Unbrick (Intel Mac).app") && zips=("../Unbrick-Mac.zip" "../Unbrick-mac-intel.zip")
  for app in "${apps[@]}"; do [ -d "$app" ] && exec open "$app"; done
  # phone edition: the apps stay zipped on the stick (FAT32 can't hold them), so unpack one to this Mac first
  for z in "${zips[@]}"; do
    if [ -f "$z" ]; then t=$(mktemp -d "${TMPDIR:-/tmp}/unbrick.XXXXXX") && ditto -x -k "$z" "$t" 2>/dev/null \
      && a=$(ls -d "$t"/*.app 2>/dev/null | head -1) && [ -n "$a" ] && exec open "$a"; fi
  done
  exec bash ./menu.sh
fi
# Unbrick's own window (with its logo in the Dock) needs pywebview; fetch it quietly for next time if it's missing
python3 -c "import webview" 2>/dev/null || (python3 -m pip install --user -q pywebview >/dev/null 2>&1 &)
echo "Repair Stick needs your password once, for disk checks and repairs."
sudo -v || { echo "Unbrick didn't open, and nothing was changed. It needs the password of an administrator of this Mac: open it again from an administrator's account."; exit 1; }
python3 gui.py
