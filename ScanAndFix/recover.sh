#!/bin/bash
# Recover deleted files (Mac, Linux, Pi).  Asks what you're looking for, rescues files from a drive with
# PhotoRec, then ranks what came back against your words, so typos and different word order still match.
# Recovered files go to the stick (never the drive being rescued, which would overwrite what you want back).
STICK="$(cd "$(dirname "$0")/.." && pwd)"
command -v photorec >/dev/null || { echo "PhotoRec is needed (Mac: brew install testdisk; Linux: apt install testdisk)."; exit 1; }
echo "Which drive were the files on?"; (diskutil list 2>/dev/null || lsblk -o NAME,SIZE,FSTYPE,LABEL,MOUNTPOINT) | sed 's/^/  /'
DEV=${RS_DEV:-}; [ -z "$DEV" ] && read -r -p "Drive (e.g. /dev/disk4 or /dev/sdb1): " DEV
[ -e "$DEV" ] || { echo "$DEV not found"; exit 1; }
Q=${RS_QUERY-}; [ -z "${RS_DEV:-}" ] && read -r -p "What are you looking for? Words from the file name, folder or contents (Enter = everything): " Q
TYPES=${RS_TYPES-}; [ -z "${RS_DEV:-}" ] && read -r -p "File types (e.g. jpg docx pdf, Enter = all): " TYPES
OUT="$STICK/Recovered/$(date +%F_%H%M)"; mkdir -p "$OUT"
OPTS="options,paranoid,fileopt,everything,disable"; for t in ${TYPES:-everything}; do OPTS="$OPTS,$t,enable"; done
[ -z "$TYPES" ] && OPTS="options,paranoid,fileopt,everything,enable"
echo "Recovering... this can take a long time on big drives."
$( [ "$(id -u)" = 0 ] || echo sudo ) photorec /log /d "$OUT/f" /cmd "$DEV" "$OPTS,search" >/dev/null 2>&1
N=$(find "$OUT" -type f | wc -l | tr -d ' '); echo "Recovered $N files into $OUT"
[ -z "$Q" ] && exit 0
# fuzzy ranking: each query word scores by closeness (typos allowed) to words in the file's name and text
python3 - "$OUT" "$Q" <<'PY'
import os, sys, re, difflib
root, q = sys.argv[1], sys.argv[2].lower()
want = [w for w in re.split(r'[^a-z0-9]+', q) if len(w) > 1]
def words(path):
    w = set(re.split(r'[^a-z0-9]+', os.path.basename(path).lower()))
    try:
        with open(path, 'rb') as f: data = f.read(200000)
        w |= set(re.split(r'[^a-z0-9]+', data.decode('utf-8', 'ignore').lower())[:20000])
    except OSError: pass
    return [x for x in w if len(x) > 1]
hits = []
for d, _, fs in os.walk(root):
    for f in fs:
        p = os.path.join(d, f); have = words(p)
        s = sum(max((difflib.SequenceMatcher(None, a, b).ratio() for b in have), default=0) for a in want) / max(len(want), 1)
        if s > 0.6: hits.append((s, p))
hits.sort(reverse=True)
print(f"\nBest matches for '{q}' (100% = exact):")
for s, p in hits[:30]: print(f"  {s*100:5.1f}%  {p}")
if not hits: print("  none close. Browse the folder: names of recovered files are often lost, so check by type.")
PY
