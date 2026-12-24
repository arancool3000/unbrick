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
export OMP_WAIT_POLICY=passive   # par2's helpers wait without using the processor: up to 30 times faster on a busy computer
command -v par2 >/dev/null || { echo "WARNING this needs the free program par2, which isn't on this computer. To add it, on a Mac: brew install par2   On Linux: sudo apt install par2"; exit 1; }
CMD=$1; SRC=$(cd "${2:-}" 2>/dev/null && pwd) || { echo "usage: protect-heal.sh protect|heal <folder>"; exit 1; }
id() { echo "$1$SRC" | (shasum 2>/dev/null || sha1sum) | cut -c1-12; }
# a Mac's hostname changes with the network it is on, so its own fixed name comes first. Older protections used the hostname.
VAULT="$STICK/Protected/$(id "$(scutil --get LocalHostName 2>/dev/null || hostname)")"; OLD="$STICK/Protected/$(id "$(hostname)")"
[ -s "$VAULT/fingerprints.sha256" ] || [ ! -s "$OLD/fingerprints.sha256" ] || VAULT=$OLD
SUMS="$VAULT/fingerprints.sha256"
if command -v shasum >/dev/null; then SHA="shasum -a 256"; else SHA=sha256sum; fi
hashall() { (cd "$SRC" && find . -type f -size -2147483648c ! -name '*.par2' -print0 | sort -z | xargs -0 $SHA); }

case $CMD in
protect)
  # everything goes into a new folder first: the old protection stays until the new one is complete
  NEW="$VAULT/new"; rm -rf "$NEW"; mkdir -p "$NEW" || { echo "WARNING the stick can't be written to. Nothing was protected."; exit 1; }
  fail() { rm -rf "$NEW"; echo "WARNING $1. This folder is NOT newly protected$([ -s "$SUMS" ] && echo "; the earlier protection is still there")."; exit 1; }
  KB=$(du -sk "$SRC" 2>/dev/null | cut -f1); ROOM=$(df -Pk "$NEW" | awk 'NR==2 {print $4}')
  [ "${ROOM:-0}" -gt $((${KB:-0} / 9)) ] || fail "the stick needs about $((KB / 9216 + 1)) MB free for this folder and has $((${ROOM:-0} / 1024)) MB"
  echo "Fingerprinting $SRC ($((KB / 1024 + 1)) MB) ..."; hashall > "$NEW/fingerprints.sha256" || fail "some files could not be read, or the stick is full"
  N=$(wc -l < "$NEW/fingerprints.sha256" | tr -d ' '); echo "  $N files fingerprinted"
  [ -s "$NEW/fingerprints.sha256" ] || fail "there are no files in it"
  BIG=$(find "$SRC" -type f -size +2147483647c 2>/dev/null | wc -l | tr -d ' ')
  [ "$BIG" -gt 0 ] && echo "  WARNING $BIG file(s) of 2 GB or more are too big for this and are not protected"
  echo "Creating repair data (10%). A big folder can take hours. You can stop at any time and nothing is lost ..."
  # par2 takes a limited number of files, so a big folder gets several sets of repair data. Empty files need none.
  (cd "$SRC" && find . -type f -size -2147483648c -size +0c ! -name '*.par2' -print0 | xargs -0 -n 1000 \
    bash -c 'new=$0 src=$1 sets=$2; shift 2; n=1; while [ -e "$new/repair-$n.par2" ]; do n=$((n+1)); done; set -o pipefail
             par2 create -r10 -B "$src" "$new/repair-$n.par2" "$@" 2>/dev/null </dev/null | awk -v RS="\r" -v part="$([ "$sets" -gt 1 ] && echo "part $n of $sets: ")" \
               "/Processing: / { sub(/.*Processing: /, \"\"); if (\$1 + 0 >= last + 10) { last = int(\$1 / 10) * 10; print \"  \" part last \"% done\"; fflush() } }" || exit 255' "$NEW" "$SRC" $(((N + 999) / 1000))) || fail "the repair data could not be made (is the stick full?)"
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
  # nearly everything changed at once is how ransomware looks, and protecting again would keep the locked versions
  if [ ${#MINE[@]} -ge 10 ] && [ $((${#MINE[@]} * 2)) -ge "$N" ]; then
    echo "WARNING ${#MINE[@]} of $N files have changed since you protected this folder. If you didn't do that, don't press Protect: open a few, and if they won't open, use Unlock files."; [ ${#DMG[@]} = 0 ] && exit 0
  elif [ ${#DMG[@]} = 0 ]; then echo "Nothing is damaged. Run protect again to include your newer versions."; exit 0; fi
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
