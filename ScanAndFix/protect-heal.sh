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
STICK="$(cd "$(dirname "$0")/.." && pwd)"
need() { command -v "$1" >/dev/null || { echo "Needs $1 (Mac: brew install $2; Linux: apt install $2)"; exit 1; }; }
need par2 par2
CMD=$1; SRC=$(cd "${2:-}" 2>/dev/null && pwd) || { echo "usage: protect-heal.sh protect|heal <folder>"; exit 1; }
ID=$(echo "$(hostname)$SRC" | (shasum 2>/dev/null || sha1sum) | cut -c1-12)
VAULT="$STICK/Protected/$ID"; mkdir -p "$VAULT"
SUMS="$VAULT/fingerprints.sha256"
if command -v shasum >/dev/null; then SHA="shasum -a 256"; else SHA=sha256sum; fi
hashall() { (cd "$SRC" && find . -type f -size -2G ! -name '*.par2' -print0 | sort -z | xargs -0 $SHA); }

case $CMD in
protect)
  echo "Fingerprinting $SRC ..."; hashall > "$SUMS"
  echo "$SRC" > "$VAULT/source.txt"; date > "$VAULT/protected-on.txt"
  N=$(wc -l < "$SUMS" | tr -d ' '); echo "  $N files fingerprinted"
  echo "Creating repair data (10%) ..."
  rm -f "$VAULT"/*.par2
  (cd "$SRC" && find . -type f -size -2G ! -name '*.par2' -print0 | xargs -0 par2 create -q -q -r10 -B "$SRC" "$VAULT/repair.par2") \
    && echo "Protected. Repair data: $(du -sh "$VAULT" | cut -f1) on the stick."
  ;;
heal)
  [ -s "$SUMS" ] || { echo "This folder was never protected on this stick."; exit 1; }
  echo "Checking every file against its fingerprint ..."
  BAD=$(cd "$SRC" && $SHA -c "$SUMS" 2>/dev/null | grep -v ': OK$')
  if [ -z "$BAD" ]; then echo "All $(wc -l < "$SUMS" | tr -d ' ') files are intact."; exit 0; fi
  echo "$BAD" | sed 's/^/  damaged or missing: /'
  echo "Rebuilding from the repair data ..."
  if (cd "$SRC" && par2 repair -q -B "$SRC" "$VAULT/repair.par2"); then echo "Healed. Every file matches its fingerprint again."
  else echo "Too much damage to rebuild everything. Restore the rest from a backup."; fi
  ;;
*) echo "usage: protect-heal.sh protect|heal <folder>"; exit 1;;
esac
