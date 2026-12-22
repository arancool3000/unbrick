#!/bin/bash
# Builds "Unbrick Boost.app" (Intel and Apple silicon) and zips it.   bash boost/build.sh OUTDIR      Needs a Mac.
set -euo pipefail
cd "$(dirname "$0")"; O=$1; A="$O/Unbrick Boost.app"; mkdir -p "$O"
clang -O2 -Wall -Wno-misleading-indentation -o "$O/t" test_limiter.c -lm; "$O/t"; rm "$O/t"
rm -rf "$A"; mkdir -p "$A/Contents/MacOS" "$A/Contents/Resources"; cp ../brand/Unbrick.icns "$A/Contents/Resources/"
clang -O2 -Wall -Werror -Wno-misleading-indentation -fobjc-arc -arch arm64 -arch x86_64 -mmacosx-version-min=14.2 \
  -framework Cocoa -framework CoreAudio -o "$A/Contents/MacOS/UnbrickBoost" main.m
cat > "$A/Contents/Info.plist" <<'P'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>pro.unbrick.boost</string>
<key>CFBundleName</key><string>Unbrick Boost</string>
<key>CFBundleExecutable</key><string>UnbrickBoost</string>
<key>CFBundleIconFile</key><string>Unbrick</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>1.0</string>
<key>CFBundleVersion</key><string>1</string>
<key>LSMinimumSystemVersion</key><string>14.2</string>
<key>LSUIElement</key><true/>
<key>NSAudioCaptureUsageDescription</key><string>Unbrick Boost makes the sound your Mac is playing louder. It never records, saves or sends it.</string>
</dict></plist>
P
plutil -lint "$A/Contents/Info.plist"; codesign --force --sign - "$A"; codesign --verify --strict "$A"
lipo -archs "$A/Contents/MacOS/UnbrickBoost"; "$A/Contents/MacOS/UnbrickBoost" --check || true
(cd "$O" && rm -f "Unbrick Boost.zip" && ditto -c -k --keepParent "Unbrick Boost.app" "Unbrick-Boost.zip")
