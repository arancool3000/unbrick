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
# saving onto the drive being rescued would overwrite the very files wanted back
disk_of() { if command -v lsblk >/dev/null; then lsblk -nrspo NAME,TYPE "$1" 2>/dev/null | awk '$2=="disk"{print $1}' | sort -u; else printf '%s\n' "$1" | sed -E 's#/dev/r?(disk[0-9]+).*#/dev/\1#'; fi; }
SD=$(disk_of "$(df -P "$STICK" 2>/dev/null | awk 'NR==2{print $1}')"); DD=$(disk_of "$DEV")
if [ -n "$SD" ] && [ -n "$DD" ] && printf '%s\n' "$SD" | grep -q -x -F "$DD"; then
  echo "Unbrick is running from $DD, the same drive you want to rescue. Saving there would overwrite the files you want back."
  echo "Run Unbrick from a different stick or drive, then try again."; exit 1; fi
OUT="$STICK/Recovered/$(date +%F_%H%M)"; mkdir -p "$OUT" && cd "$OUT" || { echo "Can't write to the stick (full or read-only?), so nothing was recovered."; exit 1; }   # photorec keeps its log here
OPTS="options,paranoid,fileopt,everything,disable"; for t in ${TYPES:-everything}; do OPTS="$OPTS,$t,enable"; done
[ -z "$TYPES" ] && OPTS="options,paranoid,fileopt,everything,enable"
count() { find "$OUT" -type f ! -name photorec.log ! -name report.xml ! -name photorec.se2 2>/dev/null | wc -l | tr -d ' '; }
echo "Reading the whole drive. This can take hours on a big one. You can leave it running."
( while kill -0 $$ && sleep 60 </dev/null >/dev/null 2>&1; do echo "  still reading: $(count) files so far"; done ) 2>/dev/null & TICK=$!
trap 'pkill -P $TICK 2>/dev/null; kill $TICK 2>/dev/null' EXIT
$( [ "$(id -u)" = 0 ] || echo sudo ) photorec /log /d "$OUT/f" /cmd "$DEV" "$OPTS,search" >/dev/null 2>&1
RC=$?; pkill -P $TICK 2>/dev/null; kill $TICK 2>/dev/null; wait $TICK 2>/dev/null; N=$(count)
FREE=$(df -Pk "$OUT" | awk 'NR==2{print $4}')
[ "$N" = 0 ] && { echo "No files were recovered$([ $RC != 0 ] && echo " (PhotoRec stopped with an error: is $DEV the right drive, and do you have administrator rights?)")."; exit 1; }
echo "Recovered $N files into $OUT"
[ "${FREE:-999999}" -lt 51200 ] && echo "WARNING the stick is full, so there is probably more to find. Move these files to another drive, then run this again."
[ -z "$Q" ] && exit 0
echo "Looking through them for: $Q"
# fuzzy ranking: each query word scores by closeness (typos allowed) to words in the file's name and text
python3 - "$OUT" "$Q" <<'PY'
import os, sys, re, difflib
root, q = sys.argv[1], sys.argv[2].lower()
want = [w for w in re.split(r'[\W_]+', q) if len(w) > 1]
PLAIN = re.compile(r'\.(jpe?g|png|gif|tiff?|heic|webp|cr2|nef|arw|dng|mp4|m4v|mov|avi|mkv|wmv|zip|gz|7z|rar|docx|xlsx|pptx|od[tsp]|exe|dll|iso)$', re.I)
def words(path):
    w = set(re.split(r'[\W_]+', os.path.basename(path).lower()))
    if PLAIN.search(path): return [x for x in w if len(x) > 1]      # nothing readable inside: only the name can match
    try:
        with open(path, 'rb') as f: data = f.read(200000)
        w |= set(re.split(r'[\W_]+', data.decode('utf-8', 'ignore').lower())[:20000])
    except OSError: pass
    return [x for x in w if len(x) > 1]
def best(a, have):      # how close the nearest word is (0 when nothing is); words that can't come near are skipped, which is what makes this quick
    if a in have: return 1.0
    la, sa = len(a), set(a)
    b = difflib.get_close_matches(a, [x for x in have if 2 * min(la, len(x)) >= 0.6 * (la + len(x)) and 2 * len(sa.intersection(x)) >= len(sa)], n=1, cutoff=0.6)
    return difflib.SequenceMatcher(None, a, b[0]).ratio() if b else 0
hits = []
for d, _, fs in os.walk(root):
    for f in fs:
        p = os.path.join(d, f); have = words(p)
        s = sum(best(a, have) for a in want) / max(len(want), 1)
        if s > 0.6: hits.append((s, p))
hits.sort(reverse=True)
print(f"\nBest matches for '{q}' (100% = exact):")
for s, p in hits[:30]: print(f"  {s*100:5.1f}%  {p}")
if not hits: print("  none close. Browse the folder: names of recovered files are often lost, so check by type.")
PY
