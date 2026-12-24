#!/bin/bash
# Unbrick: undo the last change on Linux / Raspberry Pi.
#   sudo bash undo-linux.sh            list changes and problems only, change nothing (same as "list")
#   sudo bash undo-linux.sh auto       roll back the change that started the trouble (sudo MODE=ask bash ... asks first)
#   sudo bash undo-linux.sh undo       put back whatever this tool changed last
# Any other words are passed to undo.py (list, rollback N, kernel, pi-keep, etc --apply, snapshots, history).
# sudo drops a MODE written in front of it, so without a word and without MODE=auto or ask this only looks.
HERE="$(cd "$(dirname "$0")" && pwd)"
case "${1:-}" in ''|-*) case "${MODE:-}" in auto|ask) ;; *) MODE=scan ;; esac ;; esac
LOOK=0; case "${1:-}" in list|history) LOOK=1 ;; ''|-*) [ "${MODE:-auto}" = scan ] && LOOK=1 ;; esac
if [ "$(id -u)" != 0 ] && [ $LOOK = 1 ]; then      # only looking: never ask for a password
  if command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; then exec sudo -n MODE="${MODE:-auto}" bash "$0" "$@"; fi
elif [ "$(id -u)" != 0 ]; then
  if command -v sudo >/dev/null 2>&1; then exec sudo MODE="${MODE:-auto}" bash "$0" "$@"; fi
  echo "  Undo the last change needs administrator rights: run it as root."; exit 2
fi
PY=""
for p in python3 /usr/bin/python3 /usr/local/bin/python3; do
  if command -v "$p" >/dev/null 2>&1 && "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 5) else 1)' 2>/dev/null; then PY="$p"; break; fi
done
if [ -z "$PY" ]; then
  echo "  Undo the last change needs Python 3, which this system doesn't have."
  if [ -r /var/log/apt/history.log ]; then
    echo "  The last software changes were:"
    grep -E '^(Start-Date|Commandline|Upgrade|Install|Remove):' /var/log/apt/history.log 2>/dev/null | tail -8 | cut -c1-160 | sed 's/^/    /'
  fi
  exit 2
fi
case "${1:-}" in
  ''|-*) case "${MODE:-auto}" in scan) set -- list "$@" ;; *) set -- auto "$@" ;; esac ;;
esac
exec "$PY" "$HERE/undo.py" "$@"
