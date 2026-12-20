#!/bin/bash
# Mac / Linux launcher for the gadgets fixer:  bash gadgets.sh [command] ...   (bash gadgets.sh help lists them)
# 'hw ...' runs the hardware workarounds (hwfix.sh) and needs no Python.
HERE="$(cd "$(dirname "$0")" && pwd)"
if [ "${1:-}" = hw ]; then shift; exec bash "$HERE/hwfix.sh" "$@"; fi
PY=""
for p in "${UNBRICK_PYTHON:-}" python3 /usr/local/bin/python3 /opt/homebrew/bin/python3 /usr/bin/python3; do
  [ -n "$p" ] || continue
  p=$(command -v "$p" 2>/dev/null) || continue
  # on a Mac, /usr/bin/python3 is only a stub that opens an installer until Apple's developer tools are installed
  if [ "$p" = /usr/bin/python3 ] && [ "$(uname -s)" = Darwin ] && ! xcode-select -p >/dev/null 2>&1; then continue; fi
  PY="$p"; break
done
if [ -z "$PY" ]; then
  echo "  The memory-card tools need Python 3, which isn't on this computer. On a Mac, use Unbrick.app; on Linux, install python3."
  exit 1
fi
exec "$PY" -I "$HERE/gadgets.py" "$@"
