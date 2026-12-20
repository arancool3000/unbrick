#!/bin/bash
# Opens Unbrick in its own window. Asks for the admin password with the desktop's normal prompt.
# With no screen (SSH, a server), the text menu opens instead.
cd "$(dirname "$0")"
bash finish-stick.sh fetch --background --quiet >/dev/null 2>&1   # missing extras download in the background; repairs don't wait
if [ -z "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then exec bash menu.sh; fi
exec python3 gui.py
