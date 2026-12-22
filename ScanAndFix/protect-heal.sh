#!/bin/bash
# Offline self-healing for important folders (Mac, Linux, Pi). No internet needed, ever.
#
#   protect <folder>   while the computer is healthy: fingerprint every file and store PAR2 repair data
#                      (about 10% extra) next to the stick's copy of the fingerprints
#   heal <folder>      later: find files whose contents changed or broke (the SD-card fault that swaps
#                      file contents), then rebuild them from the repair data
#
# The repair data can rebuild damaged parts of files as long as no more than ~10% of the protected
# data is damaged. It cannot bring back data that was never protected.
STICK="$(cd "$(dirname "$0")/.." && pwd)"; export LC_ALL=C   # "OK" stays "OK" in every language
need() { command -v "$1" >/dev/null || { echo "Needs $1 (Mac: brew install $2; Linux: apt install $2)"; exit 1; }; }
need par2 par2
CMD=$1; SRC=$(cd "${2:-}" 2>/dev/null && pwd) || { echo "usage: protect-heal.sh protect|heal <folder>"; exit 1; }
ID=$(echo "$(hostname)$SRC" | (shasum 2>/dev/null || sha1sum) | cut -c1-12)
VAULT="$STICK/Protected/$ID"; mkdir -p "$VAULT"
SUMS="$VAULT/fingerprints.sha256"
if command -v shasum >/dev/null; then SHA="shasum -a 256"; else SHA=sha256sum; fi
hashall() { (cd "$SRC" && find . -type f -size -2147483648c ! -name '*.par2' -print0 | sort -z | xargs -0 $SHA); }

case $CMD in
protect)
  # everything goes into a new folder first: the old protection stays until the new one is complete
  NEW="$VAULT/new"; rm -rf "$NEW"; mkdir -p "$NEW" || { echo "WARNING the stick can't be written to. Nothing was protected."; exit 1; }
  fail() { rm -rf "$NEW"; echo "WARNING $1. This folder is NOT newly protected$([ -s "$SUMS" ] && echo "; the earlier protection is still there")."; exit 1; }
  echo "Fingerprinting $SRC ..."; hashall > "$NEW/fingerprints.sha256" || fail "some files could not be read, or the stick is full"
  N=$(wc -l < "$NEW/fingerprints.sha256" | tr -d ' '); echo "  $N files fingerprinted"
  [ -s "$NEW/fingerprints.sha256" ] || fail "there are no files in it"
  BIG=$(find "$SRC" -type f -size +2147483647c 2>/dev/null | wc -l | tr -d ' ')
  [ "$BIG" -gt 0 ] && echo "  WARNING $BIG file(s) of 2 GB or more are too big for this and are not protected"
  echo "Creating repair data (10%) ..."
  # par2 takes a limited number of files, so a big folder gets several sets of repair data. Empty files need none.
  (cd "$SRC" && find . -type f -size -2147483648c -size +0c ! -name '*.par2' -print0 | xargs -0 -n 1000 \
    bash -c 'new=$0 src=$1; shift; n=1; while [ -e "$new/repair-$n.par2" ]; do n=$((n+1)); done
             par2 create -q -q -r10 -B "$src" "$new/repair-$n.par2" "$@" >/dev/null || exit 255' "$NEW" "$SRC") || fail "the repair data could not be made (is the stick full?)"
  echo "$SRC" > "$NEW/source.txt"; date > "$NEW/protected-on.txt" || fail "the stick is full"
  rm -f "$VAULT"/*.par2; mv -f "$NEW"/* "$VAULT/" && rmdir "$NEW" || { echo "WARNING the repair data could not be put in place. Run protect again."; exit 1; }
  echo "Protected. Repair data: $(du -sh "$VAULT" | cut -f1) on the stick."
  ;;
heal)
  [ -s "$SUMS" ] || { echo "This folder was never protected on this stick."; exit 1; }
  check() { (cd "$SRC" && $SHA -c "$SUMS" 2>/dev/null); }
  echo "Checking every file against its fingerprint ..."
  ALL=$(check); N=$(wc -l < "$SUMS" | tr -d ' ')
  [ "$(printf '%s\n' "$ALL" | grep -c ': ')" -ge "$N" ] || { echo "WARNING the check could not finish, so nothing was changed. Try again."; exit 1; }
  BAD=$(printf '%s\n' "$ALL" | grep -v ': OK$')
  if [ -z "$BAD" ]; then echo "All $N files are intact."; exit 0; fi
  # a file saved after the protection was made is your own newer version, not damage (a fault doesn't change its date)
  MINE=(); DMG=()
  while IFS= read -r l; do f=${l%: *}; if [ -f "$SRC/$f" ] && [ "$SRC/$f" -nt "$SUMS" ]; then MINE+=("$f"); else DMG+=("$f"); fi; done <<< "$BAD"
  list() { local x i=0; for x in "${@:2}"; do i=$((i+1)); [ $i -le 10 ] && echo "  $1: $x"; done; [ $i -gt 10 ] && echo "  and $((i-10)) more"; return 0; }
  [ ${#MINE[@]} -gt 0 ] && list "edited since, left as it is" "${MINE[@]}"
  if [ ${#DMG[@]} = 0 ]; then echo "Nothing is damaged. Run protect again to include your newer versions."; exit 0; fi
  list "damaged or missing" "${DMG[@]}"
  echo "Rebuilding from the repair data ..."
  # par2 moves a changed file aside as <name>.1 before rebuilding the old one: note the names, to put your versions back
  ASIDE=(); for f in "${MINE[@]}"; do n=1; while [ -e "$SRC/$f.$n" ]; do n=$((n+1)); done; ASIDE+=("$n"); done
  (cd "$SRC" && for p in "$VAULT"/repair*.par2; do case "$p" in *.vol*) continue;; esac; par2 repair -q -B "$SRC" "$p" >/dev/null; done)
  i=0; for f in "${MINE[@]}"; do n=${ASIDE[$i]}; i=$((i+1)); [ -e "$SRC/$f.$n" ] && mv -f "$SRC/$f.$n" "$SRC/$f"; done
  NOW=$(check); LEFT=(); for f in "${DMG[@]}"; do printf '%s\n' "$NOW" | grep -Fxq -- "$f: OK" || LEFT+=("$f"); done
  if [ ${#LEFT[@]} = 0 ]; then echo "Healed. Every damaged file matches its fingerprint again (a damaged version is kept beside it, ending in .1)."
  else list "could not be rebuilt" "${LEFT[@]}"; echo "WARNING too much damage to rebuild everything. Restore the rest from a backup."; exit 1; fi
  ;;
*) echo "usage: protect-heal.sh protect|heal <folder>"; exit 1;;
esac
