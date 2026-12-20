#!/bin/bash
# Quarantine one flagged file (Mac and Linux): analyse it, lock it in an encrypted zip
# (password: infected) so it can't run, then delete the original only if you say so.
f="$1"; sig="$2"; QDIR="$3"; REPORT="$4"
say_() { echo "$*" | tee -a "$REPORT"; }
[ -f "$f" ] || { say_ "    (file already gone)"; exit 0; }
hash=$(shasum -a 256 "$f" 2>/dev/null || sha256sum "$f"); hash=${hash%% *}
say_ "    analysis: $(file -b "$f" | cut -c1-80)"
say_ "    size $(wc -c < "$f" | tr -d ' ') bytes, SHA256 $hash"
say_ "    modified $(date -r "$f" 2>/dev/null)"
command -v codesign >/dev/null && say_ "    signature: $(codesign -dv "$f" 2>&1 | grep -E 'Authority=' | head -1 || echo none)"
say_ "    look it up: https://www.virustotal.com/gui/file/$hash"
[ "${MODE:-ask}" = scan ] && { say_ "    (scan only: left in place)"; exit 0; }
zip -q -j -P infected "$QDIR/${hash:0:16}.zip" "$f" && say_ "    locked in quarantine: $QDIR/${hash:0:16}.zip"
if [ "${MODE:-ask}" = auto ]; then a=y; say_ "    (automatic: original removed, safe copy kept in quarantine)"
else read -r -p "    Delete the original now? [y/N] " a </dev/tty; fi
if [[ $a =~ ^[yY] ]]; then rm -f "$f" && say_ "    original deleted"; else say_ "    original left in place"; fi
