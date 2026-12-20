#!/bin/bash
# Double-click: opens the Repair Stick in your browser. Asks for the Mac's password once.
cd "$(dirname "$0")"
bash finish-stick.sh fetch --background --quiet >/dev/null 2>&1   # missing extras download in the background; repairs don't wait
echo "Repair Stick needs your password once, for disk checks and repairs."
sudo -v && python3 gui.py
