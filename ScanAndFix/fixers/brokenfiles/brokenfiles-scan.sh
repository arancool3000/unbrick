#!/bin/bash
# Unbrick: the "broken files" step of the automatic Scan & Fix, for Mac and Linux / Raspberry Pi.
#   bash brokenfiles-scan.sh [scan|auto] [seconds]
# scan: only report damaged files.  auto: also write repaired copies next to them (originals never change).
# Prints plain-English lines, "BROKENFILES: ..." lines per damaged file and one "BROKENFILES-SUMMARY ..." line.
# Bash 3.2 compatible.
export UNBRICK_MARKERS=1
MODE=${1:-auto}
SECS=${2:-300}
HERE=$(cd "$(dirname "$0")" && pwd)
PY=$(command -v python3 2>/dev/null)
# a Mac without the developer tools has only a stub python3 that pops up an installer: don't trigger it
if [ "$PY" = /usr/bin/python3 ] && [ "$(uname)" = Darwin ] && ! xcode-select -p >/dev/null 2>&1; then PY=""; fi
if [ -z "$PY" ]; then
  echo "Broken files: skipped (Python 3 is not available on this computer)."
  echo "BROKENFILES-SUMMARY checked=0 damaged=0 repaired=0 partial=0 failed=0 empty=0 fine=0"
  exit 0
fi
echo "== Damaged documents, photos and videos =="
if [ "$MODE" = scan ]; then
  "$PY" "$HERE/fixfile.py" --scan --check --limit-seconds "$SECS" 2>/dev/null
else
  "$PY" "$HERE/fixfile.py" --scan --limit-seconds "$SECS" 2>/dev/null
fi
rc=$?
[ $rc -gt 1 ] && echo "Broken files: the check stopped early (nothing was changed)."
exit 0
