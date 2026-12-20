#!/bin/bash
# Double-click to scan and repair this Mac. Asks for the Mac's password once (for disk checks).
# Viruses are quarantined in an encrypted archive (password: infected), never auto-deleted.
STICK="$(cd "$(dirname "$0")/.." && pwd)"
STAMP=$(date +%F_%H%M); HOST=$(scutil --get ComputerName 2>/dev/null || hostname)
REPORT="$STICK/Reports/$HOST-$STAMP.txt"; QDIR="$STICK/Quarantine/$HOST-$STAMP"
mkdir -p "$STICK/Reports" "$QDIR"
say_() { echo "$*" | tee -a "$REPORT"; }
ask() {   # MODE=auto: yes to safe fixes. MODE=scan: change nothing. Otherwise ask.
  case "${MODE:-ask}" in
    auto) echo "$1 -> yes (automatic)" | tee -a "$REPORT"; return 0;;
    scan) echo "$1 -> skipped (scan only)" | tee -a "$REPORT"; return 1;;
  esac
  read -r -p "$1 [y/N] " a </dev/tty; [[ $a =~ ^[yY] ]]; }
# Apple silicon or Intel? (uname -m says x86_64 under Rosetta, so ask the hardware; old Intel macOS has no such key)
if [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ]; then ARM=1; else ARM=; fi

say_ "=== Scan & Fix: $HOST, $(date) ==="
say_ ""; say_ "[1/6] Disk health"
diskutil info / | grep -E "SMART|Device / Media|Volume Free" | sed 's/^/  /' | tee -a "$REPORT"

say_ ""; say_ "[2/6] File system check (read-only)"
if diskutil verifyVolume / 2>&1 | tee -a "$REPORT" | grep -q "appears to be OK"; then say_ "  OK"
elif [ -n "$ARM" ]; then say_ "  Problems found. Fixing the startup disk needs Recovery Mode: hold the power button at startup → Options → Disk Utility → First Aid."
else say_ "  Problems found. Fixing the startup disk needs Recovery Mode: restart holding Command-R → Disk Utility → First Aid."; fi

say_ ""; say_ "[3/6] Apps that crashed recently"
ls -t ~/Library/Logs/DiagnosticReports /Library/Logs/DiagnosticReports 2>/dev/null | grep -E "\.(ips|crash)$" | head -15 | sed 's/^/  /' | tee -a "$REPORT"

say_ ""; say_ "[4/6] Things that start automatically"
ls ~/Library/LaunchAgents /Library/LaunchAgents /Library/LaunchDaemons 2>/dev/null | grep -v -E "^com\.apple|^$|:$" | sed 's/^/  /' | tee -a "$REPORT"

say_ ""; say_ "[5/6] Free space and clean-up"
df -h / | tail -1 | sed 's/^/  /' | tee -a "$REPORT"
CACHE=$(du -sh ~/Library/Caches 2>/dev/null | cut -f1); say_ "  app caches: $CACHE"
if ask "  Clear app caches (safe; apps rebuild them)?"; then rm -rf ~/Library/Caches/* 2>/dev/null; say_ "  caches cleared"; fi

say_ ""; say_ "[extra] Battery, network, hardware test"
BAT=$(system_profiler SPPowerDataType 2>/dev/null)
if echo "$BAT" | grep -q "Cycle Count"; then
  cyc=$(echo "$BAT" | awk -F: '/Cycle Count/{gsub(/ /,"",$2);print $2;exit}')
  cond=$(echo "$BAT" | awk -F: '/Condition/{sub(/^ */,"",$2);print $2;exit}')
  maxc=$(echo "$BAT" | awk -F: '/Maximum Capacity/{gsub(/[ %]/,"",$2);print $2;exit}')
  if [ -z "$maxc" ]; then   # older macOS (10.15, 11) doesn't print it: work it out from the battery's own numbers
    maxc=$(ioreg -r -c AppleSmartBattery 2>/dev/null | awk -F'= ' '/"AppleRawMaxCapacity" =/{r=$2} /"MaxCapacity" =/{m=$2} /"DesignCapacity" =/{d=$2}
           END{if(r=="")r=m; if(d>0 && r>100) printf "%d", r*100/d}')
  fi
  say_ "  battery: ${maxc:-?}% of its original capacity, $cyc charge cycles, condition: ${cond:-unknown}"
  if [ "${cond:-Normal}" != "Normal" ] || [ "${maxc:-100}" -lt 80 ] 2>/dev/null || [ "${cyc:-0}" -gt 1000 ] 2>/dev/null; then
    say_ "  WARNING: the battery is worn. This laptop may shut down suddenly or not turn on away from the charger. Plan a battery replacement."; fi
else say_ "  no battery (desktop Mac)"; fi
if ping -c1 -t3 1.1.1.1 >/dev/null 2>&1; then say_ "  internet OK"; else say_ "  no internet connection"
  if ask "  Flush the DNS cache and renew the network address?"; then sudo dscacheutil -flushcache; sudo killall -HUP mDNSResponder; sudo ipconfig set en0 DHCP 2>/dev/null; say_ "  network refreshed"; fi; fi
if [ -n "$ARM" ]; then say_ "  For a full hardware test: shut down, then hold the power button at startup for Apple Diagnostics."
else say_ "  For a full hardware test: shut down, then hold D at startup for Apple Diagnostics."
  say_ "  Power, fan, battery or startup trouble on an Intel Mac: reset NVRAM (hold Option-Command-P-R at startup for 20 seconds) and the SMC (see Guide/Old-Mac.md)."; fi

say_ ""; say_ "[6/6] Virus scan (ClamAV)"
# First scanner that actually runs here: one already installed (MacPorts; Homebrew only when not root), then the stick's own copy,
# then the stick's copy for older Macs. A copy built for a newer macOS won't start on 10.15 or 11, so try each one.
# This runs as root, so a scanner already on the Mac is only used when root owns it and its folder and nobody else
# can change them (MacPorts). A Homebrew copy belongs to the user, and anything running as that user (the malware
# being looked for) could have swapped it for its own program.
safe_() {
  [ "$(id -u)" = 0 ] || return 0
  case $1 in "$STICK"/*) return 0;; esac
  for p in "$1" "$(dirname "$1")"; do
    set -- $(stat -L -f '%u %Lp' "$p" 2>/dev/null)
    [ "${1:-x}" = 0 ] || return 1
    case ${2:-777} in *[2367]? | *[2367]) return 1;; esac
  done; }
CLAM=; CLAMDIR=; HAVE=
for c in "$(command -v clamscan 2>/dev/null)" /usr/local/bin/clamscan /opt/local/bin/clamscan /opt/homebrew/bin/clamscan \
         "$STICK/Tools/Mac/clamav/bin/clamscan" "$STICK/Tools/Mac/clamav-legacy/bin/clamscan"; do
  [ -n "$c" ] && [ -x "$c" ] && safe_ "$c" || continue; HAVE=1
  if { "$c" --version; } >/dev/null 2>&1; then CLAM=$c; CLAMDIR=$(dirname "$(dirname "$c")"); break; fi
done
[ -n "$CLAM" ] && [ -d "$CLAMDIR/etc/certs" ] && export CVD_CERTS_DIR="$CLAMDIR/etc/certs"
if [ -z "$CLAM" ] && [ -n "$HAVE" ]; then
  say_ "  NOTE: virus scan skipped. The virus scanner on this stick needs a newer macOS than this Mac has ($(sw_vers -productVersion 2>/dev/null))."
  say_ "  Other ways to scan this Mac are in Guide/Old-Mac.md."
elif [ -n "$CLAM" ]; then
  "$CLAM" --database="$STICK/Tools/clamav-db" -r -i --no-summary --exclude-dir=Quarantine ~ /Applications /Library  2>"$QDIR/scan-errors.txt" | while IFS= read -r line; do
    f="${line%: *}"; sig="${line##*: }"; sig="${sig% FOUND}"
    say_ "  FOUND: $sig in $f"; if [ -t 0 ] || [ -r /dev/tty -a "${MODE:-ask}" = ask ]; then bash "$STICK/ScanAndFix/quarantine.sh" "$f" "$sig" "$QDIR" "$REPORT" </dev/tty; else bash "$STICK/ScanAndFix/quarantine.sh" "$f" "$sig" "$QDIR" "$REPORT" </dev/null; fi
  done
  rc=${PIPESTATUS[0]}   # 128 and up: the scanner itself quit part way (it started, then crashed or was stopped)
  if [ "${rc:-0}" -ge 128 ]; then say_ "  WARNING: the virus scan stopped before it finished, so it can't say this Mac is clean. Run it again, or see Guide/Old-Mac.md."
  elif grep -q -E "Error|ERROR|Broken" "$QDIR/scan-errors.txt" 2>/dev/null; then say_ "  WARNING: the virus scan could not run: $(grep -m1 -E 'Error|ERROR|Broken' "$QDIR/scan-errors.txt")"
  elif ! grep -q "FOUND:" "$REPORT"; then say_ "  nothing found"; fi
else say_ "  ClamAV not found on the stick"; fi

say_ ""; say_ "Done. Report saved to $REPORT"
[ "${MODE:-ask}" = ask ] && read -r -p "Ask an AI (Claude or ChatGPT) to help fix what was found? [y/N] " a </dev/tty && [[ $a =~ ^[yY] ]] && bash "$STICK/ScanAndFix/ai-help.sh" "$REPORT"
read -r -p "Press Enter to close"
