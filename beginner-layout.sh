#!/bin/bash
# Tidy an Unbrick drive into the beginner layout. Run on a Mac (or Linux) with the drive mounted:
#   bash beginner-layout.sh /Volumes/Unbrick
# Top of the drive afterwards:  Start Unbrick (Windows).exe   Start Unbrick (Mac).command   Start Unbrick (Linux).sh   System files/
# Things computers need at the top to start from the drive (EFI, ventoy, unbrick, boot images' menu) stay there but hidden.
set -u
D=${1:?drive folder, e.g. /Volumes/Unbrick}; SF="$D/System files"
[ -d "$D" ] || { echo "No such drive: $D"; exit 1; }
[ -d "$D/ScanAndFix" ] || [ -d "$SF/ScanAndFix" ] || { echo "That isn't an Unbrick stick (it has no ScanAndFix folder), so nothing was moved."; exit 1; }
mkdir -p "$SF" || { echo "The stick can't be written to, so nothing was moved."; exit 1; }
KEEP='^(System files|EFI|ventoy|unbrick|config\.txt|start4\.elf|fixup4\.dat|Start Unbrick.*|\.fseventsd|\.Spotlight-V100|\.Trashes|\.TemporaryItems|\.DocumentRevisions-V100|System Volume Information|\$RECYCLE\.BIN|\._.*|\.DS_Store)$'
merge() {   # put the contents of folder $1 into folder $2: a file from $1 wins, and nothing that is only in $2 is lost
  local x n
  for x in "$1"/* "$1"/.[!.]*; do
    [ -e "$x" ] || continue; n=$(basename "$x")
    if [ -d "$x" ] && [ -d "$2/$n" ]; then merge "$x" "$2/$n"; else mv -f "$x" "$2/"; fi
  done
  rmdir "$1" 2>/dev/null
}
for f in "$D"/* "$D"/.[!.]*; do
  [ -e "$f" ] || continue; n=$(basename "$f")
  echo "$n" | grep -qE "$KEEP" && continue
  # a second run, after copying a newer Unbrick to the top: keep the person's reports, backups, quarantine and downloaded tools
  case $n in Reports|Backups|Quarantine|Learned|Tools|.unbrick-finish|.unbrick-spare) [ -d "$f" ] && [ -d "$SF/$n" ] && { merge "$f" "$SF/$n"; continue; } ;; esac
  if [ -e "$SF/$n" ]; then rm -rf "$SF/$n.old"; mv "$SF/$n" "$SF/$n.old"; fi
  mv "$f" "$SF/" && rm -rf "$SF/$n.old"
done
# launchers
if [ -f "$SF/Unbrick.exe" ]; then cp "$SF/Unbrick.exe" "$D/Start Unbrick (Windows).exe"; fi   # selfcheck.py keeps this copy up to date
launcher() {   # launcher FILE "SCRIPT IN ScanAndFix" "FIRST COMMENT LINE"
  { printf '#!/bin/bash\n# %s\nSTART="%s"\n' "$3" "$2"; cat <<'EOF'
SF="$(cd "$(dirname "$0")" && pwd)/System files"
go() { cd "$SF/ScanAndFix" 2>/dev/null && [ -s "$START" ] && exec bash "./$START"; }
go
# only when that file is missing: let any good copy of the stick's own checker mend the stick
echo "Part of Unbrick is missing from this stick (an update may have been cut short). Trying to mend it..."
H=$(sed -n 's/^\([0-9a-f]*\) [ *]ScanAndFix\/selfcheck\.py$/\1/p' "$SF/MANIFEST.sha256" 2>/dev/null)
if command -v python3 >/dev/null && { [ "$(uname)" != Darwin ] || [ "$(command -v python3)" != /usr/bin/python3 ] || xcode-select -p >/dev/null 2>&1; }; then
  for s in "$SF/ScanAndFix/selfcheck.py" "$SF/.unbrick-spare/${H:0:2}/$H" "$SF"/Backups/update-*/ScanAndFix/selfcheck.py; do
    [ -f "$s" ] && [ -s "$s" ] && python3 -B "$s" heal --yes --stick "$SF"
    go
  done
fi
echo "It couldn't be mended from here. Your own files on the stick are fine."
echo "Download Unbrick-USB.zip from github.com/arancool3000/unbrick/releases/latest, open it, and copy its ScanAndFix"
echo "folder into the folder \"System files\" on this stick. Then start Unbrick again and press Update."
[ -t 0 ] && read -r -p "Press Enter to close. " _
EOF
  } > "$1"
}
launcher "$D/Start Unbrick (Mac).command" "Start Here (Mac).command" "Double-click to start Unbrick on this Mac."
launcher "$D/Start Unbrick (Linux).sh" "Start Here (Linux and Pi).sh" 'Start Unbrick on this Linux computer or Raspberry Pi (double-click, or: bash "Start Unbrick (Linux).sh").'
chmod +x "$D/Start Unbrick (Mac).command" "$D/Start Unbrick (Linux).sh" 2>/dev/null
# boot menu (Ventoy) now finds its disk images inside System files
if [ -f "$D/ventoy/ventoy.json" ]; then
  python3 - "$D/ventoy/ventoy.json" <<'PY'
import json, sys, re
p = sys.argv[1]; d = json.load(open(p))
fix = lambda s: re.sub(r'^/(?!System files/)([^/]+\.iso)$', r'/System files/\1', s) if isinstance(s, str) else s
def walk(o):
    if isinstance(o, dict): return {k: walk(v) for k, v in o.items()}
    if isinstance(o, list): return [walk(v) for v in o]
    return fix(o)
json.dump(walk(d), open(p, "w"), indent=4)
PY
fi
# hide what only the computer's start-up needs
for h in EFI ventoy unbrick; do [ -e "$D/$h" ] && { chflags hidden "$D/$h" 2>/dev/null || fatattr +h "$D/$h" 2>/dev/null; }; done
# a released stick brings its own signed list of files: a new one would call a damaged file genuine
if [ -s "$SF/MANIFEST.sha256" ]; then python3 "$SF/ScanAndFix/selfcheck.py" verify --stick "$SF" | tail -1
else python3 "$SF/ScanAndFix/selfcheck.py" manifest --stick "$SF" | tail -1; fi
echo "Beginner layout done: $(ls "$D" | tr '\n' ' ')"
