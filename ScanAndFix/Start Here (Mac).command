#!/bin/bash
# Double-click: opens the Repair Stick in your browser. Asks for the Mac's password once.
cd "$(dirname "$0")"
# On macOS 10.15 and 11, "python3" is only a placeholder until Apple's developer tools are installed, and running it
# pops up an install box. Without a real Python, open the Unbrick app instead, or the text menu (needs nothing).
if ! command -v python3 >/dev/null || { [ "$(command -v python3)" = /usr/bin/python3 ] && ! xcode-select -p >/dev/null 2>&1; }; then
  apps=("../Unbrick (Intel Mac).app")   # Unbrick.app is built for Apple silicon only: an Intel Mac refuses it
  [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ] && apps=("../Unbrick.app" "../Unbrick (Intel Mac).app")
  for app in "${apps[@]}"; do [ -d "$app" ] && exec open "$app"; done
  exec bash ./menu.sh
fi
echo "Repair Stick needs your password once, for disk checks and repairs."
sudo -v && python3 gui.py
