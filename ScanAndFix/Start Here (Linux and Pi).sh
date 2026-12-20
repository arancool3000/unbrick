#!/bin/bash
# Run: bash "Start Here (Linux and Pi).sh"   Opens the Repair Stick in the browser (text menu if there's no screen).
cd "$(dirname "$0")"
if [ -z "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then exec bash menu.sh; fi
sudo -v && python3 gui.py
