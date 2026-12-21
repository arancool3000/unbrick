#!/bin/bash
# Double-click: downloads the latest Unbrick app and puts it in Applications.
# No internet? Uses the copy on this stick instead.
cd "$(dirname "$0")"
Z=Unbrick-mac-intel.zip; [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ] && Z=Unbrick-Mac.zip
T=$(mktemp -d "${TMPDIR:-/tmp}/unbrick-app.XXXXXX") || exit 1
echo "Getting the latest Unbrick app..."
if curl -fL --progress-bar -o "$T/u.zip" "https://github.com/arancool3000/unbrick/releases/latest/download/$Z"; then
  echo "Downloaded."
else
  S=$(ls "./$Z" "./System files/$Z" "../$Z" 2>/dev/null | head -1)
  [ -n "$S" ] || { echo "No internet and no copy of the app on this stick. Connect to the internet and try again."; read -n1 -p "Press any key to close."; exit 1; }
  echo "No internet: using the copy on this stick."; cp "$S" "$T/u.zip"
fi
ditto -x -k "$T/u.zip" "$T/x" && A=$(ls -d "$T"/x/*.app 2>/dev/null | head -1)
[ -n "$A" ] || { echo "The download was damaged. Try again."; read -n1 -p "Press any key to close."; exit 1; }
D=/Applications; [ -w "$D" ] || D="$HOME/Applications"; mkdir -p "$D"
rm -rf "$D/Unbrick.app"; ditto "$A" "$D/Unbrick.app" && xattr -dr com.apple.quarantine "$D/Unbrick.app" 2>/dev/null
rm -rf "$T"
echo "Unbrick is in $D. Opening it now..."
open "$D/Unbrick.app"
