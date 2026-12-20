#!/bin/bash
# Double-click: opens the Repair Stick in your browser. Asks for the Mac's password once.
cd "$(dirname "$0")"; echo "Repair Stick needs your password once, for disk checks and repairs."
sudo -v && python3 gui.py
