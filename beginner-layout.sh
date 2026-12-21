#!/bin/bash
# Tidy an Unbrick drive into the beginner layout. Run on a Mac (or Linux) with the drive mounted:
#   bash beginner-layout.sh /Volumes/Unbrick
# Top of the drive afterwards:  Start Unbrick (Windows).exe   Start Unbrick (Mac).command   Start Unbrick (Linux).sh   System files/
# Things computers need at the top to start from the drive (EFI, ventoy, unbrick, boot images' menu) stay there but hidden.
set -u
D=${1:?drive folder, e.g. /Volumes/Unbrick}; SF="$D/System files"
[ -d "$D" ] || { echo "No such drive: $D"; exit 1; }
mkdir -p "$SF"
KEEP='^(System files|EFI|ventoy|unbrick|Start Unbrick.*|\.fseventsd|\.Spotlight-V100|\.Trashes|System Volume Information|\._.*|\.DS_Store)$'
for f in "$D"/* "$D"/.[!.]*; do
  [ -e "$f" ] || continue; n=$(basename "$f")
  echo "$n" | grep -qE "$KEEP" && continue
  if [ -e "$SF/$n" ]; then rm -rf "$SF/$n.old"; mv "$SF/$n" "$SF/$n.old"; fi
  mv "$f" "$SF/" && rm -rf "$SF/$n.old"
done
# launchers
if [ -f "$SF/Unbrick.exe" ]; then cp "$SF/Unbrick.exe" "$D/Start Unbrick (Windows).exe"; fi
cat > "$D/Start Unbrick (Mac).command" <<'EOF'
#!/bin/bash
# Double-click to start Unbrick on this Mac.
cd "$(dirname "$0")/System files/ScanAndFix" && exec bash "./Start Here (Mac).command"
EOF
cat > "$D/Start Unbrick (Linux).sh" <<'EOF'
#!/bin/bash
# Start Unbrick on this Linux computer or Raspberry Pi (double-click, or: bash "Start Unbrick (Linux).sh").
cd "$(dirname "$0")/System files/ScanAndFix" && exec bash "./Start Here (Linux and Pi).sh"
EOF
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
python3 "$SF/ScanAndFix/selfcheck.py" manifest --stick "$SF" | tail -1
echo "Beginner layout done: $(ls "$D" | tr '\n' ' ')"
