#!/bin/bash
# Make a privacy-safe copy of a scan report before it is sent to an online AI.
#   bash ai-safe-report.sh [report.txt]          (default: the newest report on the stick)
# Prints the path of the cleaned copy on stdout (Reports/ai-safe/report-<date>.txt; the
# computer's name is left out of the file name). Messages go to stderr.
# The original report is never changed. User names, computer and Wi-Fi names, addresses,
# serial numbers, e-mails, keys and personal file names are replaced by redact.py.
# Without Python 3 a basic clean is done with sed, and it says so.
# Extra words to hide: one per line in the stick's ai-private-words.txt (optional).
STICK="$(cd "$(dirname "$0")/.." && pwd)"
HERE="$STICK/ScanAndFix"
OUTDIR="$STICK/Reports/ai-safe"
say() { echo "$*" >&2; }

REPORT="${1:-}"
if [ -z "$REPORT" ]; then
  REPORT=$(ls -t "$STICK"/Reports/*.txt 2>/dev/null | grep -v -E -- '-ai\.txt$' | while IFS= read -r f; do head -c 4096 "$f" | grep -q '=== Scan & Fix' && { printf '%s\n' "$f"; break; }; done)
fi
case "$REPORT" in -*) REPORT="./$REPORT";; esac     # a name starting with "-" is not an option
[ -n "$REPORT" ] && [ -f "$REPORT" ] || { say "No scan report found. Run the Scan and Fix tool first."; exit 1; }

# already a cleaned copy: nothing to do
case "$(cd "$(dirname "$REPORT")" 2>/dev/null && pwd)" in
  "$OUTDIR") echo "$REPORT"; exit 0;;
esac

mkdir -p "$OUTDIR" 2>/dev/null || { say "Could not write to the stick. Check it isn't full or locked."; exit 1; }
base=$(basename "$REPORT" .txt)
stamp=$(echo "$base" | grep -o -E '[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{4,6}' | tail -1)
[ -n "$stamp" ] || stamp=$(date +%Y-%m-%d_%H%M%S)
suffix=""; case "$base" in *-ai) suffix="-ai";; esac
OUT="$OUTDIR/report-$stamp$suffix.txt"

# a working Python 3 (macOS has a python3 stub that pops up an installer without the developer tools)
PY=""
if [ -z "${UNBRICK_NO_PYTHON:-}" ]; then
  for c in python3 python; do
    p=$(command -v "$c" 2>/dev/null) || continue
    if [ "$(uname -s)" = Darwin ] && [ "$p" = /usr/bin/python3 ] && ! xcode-select -p >/dev/null 2>&1; then continue; fi
    if "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 6) else 1)' >/dev/null 2>&1; then PY="$p"; break; fi
  done
fi

if [ -n "$PY" ]; then
  set -- "$REPORT" -o "$OUT" --force --summary --stick "$STICK"
  [ -f "$STICK/ai-private-words.txt" ] && set -- "$@" --terms-file "$STICK/ai-private-words.txt"
  if ! "$PY" "$HERE/redact.py" "$@"; then
    rm -f "$OUT" "$OUT.part" 2>/dev/null
    say "The report was not sent, to keep your details private."
    exit 1
  fi
else
  # Basic clean (no Python). Cruder than redact.py: it hides whole paths under home folders.
  export LC_ALL=C      # any bytes are fine: a Mac's awk and sed stop at letters they can't decode
  # literal text in an -E pattern, matching capitals and small letters (an older Mac's sed has no "ignore case" option)
  esc() { printf '%s' "$1" | sed -e 's/[]\/$*.^[|+?(){}]/\\&/g' | awk '{ out = ""; for (i = 1; i <= length($0); i++) { c = substr($0, i, 1)
            out = out ((c ~ /[A-Za-z]/) ? "[" toupper(c) tolower(c) "]" : c) } print out }'; }
  # "Wi-Fi: Name", but not "Wi-Fi: on"
  wf='^[ ]*([-*][ ]+)?([Cc]onnected to[ ]+)?([Ww][Ii]-?[Ff][Ii]|WLAN|wlan)[ ]*:[ ]*'
  wstate='([Oo]n|[Oo]ff|OK|[Oo]k|[Yy]es|[Nn]o|[Nn]ot|[Nn]one|[Uu]p|[Dd]own|[Ee]nabled|[Dd]isabled|[Cc]onnected|[Dd]isconnected|[Ww]orking|[Pp]ower|[Ss]ignal|[Tt]urn|[Cc]heck|[Jj]oin)([^A-Za-z]|$)'
  hosts=$( { hostname 2>/dev/null; hostname -s 2>/dev/null; scutil --get ComputerName 2>/dev/null
             scutil --get LocalHostName 2>/dev/null; echo "$base" | sed -n -E 's/^(.+)-[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{4,6}(-ai)?$/\1/p'
             sed -n -E 's/^=== Scan & Fix: (.*), .* ===.*$/\1/p' "$REPORT"; } 2>/dev/null | sort -u)
  words=$( { id -un 2>/dev/null; echo "${USER:-}"
             grep -o -E '(/Users|/home|/media)/[^/ :]+' "$REPORT" | sed -E 's#^/(Users|home|media)/##'
             sed -n -E 's/^(.+):802-11-wireless$/\1/p; s/.*wifi[ ]+connected[ ]+(.+)$/\1/p
                        s/^[[:space:]]*(SSID|Profile|Current Wi-Fi Network)[ ]*:[ ]*(.+)$/\2/p' "$REPORT"
             sed -n -E 's/^[[:space:]]*([Hh]ost ?[Nn]ame|Static hostname|Computer Name|Computer[Nn]ame|Device name|Registered Owner|Full Name|Real Name)[ .]*[:=][[:space:]]*(.+)$/\2/p
                        s/.*ESSID:"([^"]+)".*/\1/p
                        s/^([A-Za-z0-9_.-]+:)?(wifi|802-11-wireless):connect[^:]*:(.+)$/\3/p' "$REPORT"
             grep -E "$wf" "$REPORT" | grep -v -E "$wf$wstate" | sed -E "s/$wf//" | awk 'length($0) <= 32 && /[A-Z0-9 ]/'
             grep -o -E '(DESKTOP|LAPTOP|WIN)-[A-Z0-9]{6,11}' "$REPORT"
             echo "$hosts"
             echo "$hosts" | sed -n -E 's/^([A-Za-z]{3,})-(MacBook|iMac|Mac|MBP|MBA|PC|Laptop|Desktop).*/\1/p'   # Jane-PC -> Jane
             echo "$hosts" | sed -E "s/('|’)//g; s/ /-/g"                     # Jane's MacBook Pro -> Janes-MacBook-Pro
             echo "$hosts" | sed -n -E "s/^(.+)('|’)s .*/\1/p" | awk '{ print; n = split($0, a, " "); if (n > 1) for (i = 1; i <= n; i++) print a[i] }'   # -> Jane Doe, Jane, Doe
             [ -f "$STICK/ai-private-words.txt" ] && grep -v '^#' "$STICK/ai-private-words.txt"
           } 2>/dev/null | tr -d '\r' | sed -E 's/[[:space:]]+$//' | grep -v -x -i -E 'root|admin|pi|shared|public|guest|user|home|test|localhost(\.localdomain)?|raspberrypi|ubuntu|debian|kali|fedora|server|desktop|laptop|imac|mac([ -](mini|pro|studio))?|macbook([ -](pro|air))?' \
             | awk 'length($0) >= 3' | sort -u | awk '{ print length($0) "\t" $0 }' | sort -rn | cut -f2-)
  script=$(mktemp "${TMPDIR:-/tmp}/unbrick-redact.XXXXXX") || { say "Could not make a private copy. Nothing was sent."; exit 1; }
  {
    echo 's/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/[EMAIL]/g'
    echo 's/[0-9]{6}([ -]?[0-9]{6}){7}/[SECRET]/g; s/([A-Z0-9]{4}-){5}[A-Z0-9]{4}/[SECRET]/g'      # BitLocker and FileVault recovery keys
    echo "s/(SSID[ ]*=?[ ]*|connection )[\"'][^\"']*[\"']/\\1[WIFI]/g; s#(system-connections/).*nmconnection#\\1[WIFI].nmconnection#"
    echo 's/((^|[^A-Za-z])(S\/N|SN|ID_SERIAL(_SHORT)?|Serial|Service Tag|Seriennummer|sn)[ ]*[:=][ ]*).*/\1[SERIAL]/'
    echo 's/((^|[^A-Za-z])(SN|SerialNumber|serial)[ ]+)[A-Z0-9-]{8,}/\1[SERIAL]/g; s#(by-id/[A-Za-z0-9_-]*_)[A-Za-z0-9-]+#\1[SERIAL]#g; s/(VID_[0-9A-Fa-f]{4}&PID_[0-9A-Fa-f]{4}\\)[A-Za-z0-9]{6,}/\1[SERIAL]/g'
    echo 's#(://[^/:@ ]+:)[^/@ ]+@#\1[SECRET]@#g; s/(--password[ ]+)[^ ]+/\1[SECRET]/g; s#(api/webhooks/)[^ ]+#\1[SECRET]#g; s#(hooks\.slack\.com/services/)[^ ]+#\1[SECRET]#g'
    echo 's/((VIN|[Vv]ehicle ID)[): =]+)[A-HJ-NPR-Z0-9]{11,17}/\1[SERIAL]/g'
    echo 's/glpat-[A-Za-z0-9_-]{20,}/[SECRET]/g; s/(("|^|[^A-Za-z])(password|psk|passphrase|[Pp]asswort|[Kk]ennwort)["]?[ ]*[:=][ ]*).*/\1[SECRET]/'
    echo 's/([ug]id=[0-9]+\()[^)]*/\1[USER]/g; s/S-1-5-21(-[0-9]+){3}/[ID]/g'
    echo 's/(sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|AKIA[0-9A-Z]{16}|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_.-]+)/[SECRET]/g'
    echo 's/([A-Za-z_]*(api_?key|API_?KEY|token|TOKEN|secret|SECRET|password|Password|PASSWORD|passwd)[A-Za-z_]*[ ]*[:=][ ]*).*/\1[SECRET]/'
    echo 's/(Key Content[ ]*:[ ]*).*/\1[SECRET]/'
    # logins in commands, PINs, Windows product keys, phone numbers
    echo 's/(curl[ ][^|;&]*(-u|-U|--user|--proxy-user)[ =]?)[^ :]+:[^ ]+/\1[SECRET]/g; s/((mysql|mariadb)[A-Za-z_-]*[ ]([^|;&]*[ ])?-p)[^ ]+/\1[SECRET]/g; s/(sshpass[ ]+-p[ ]*)[^ ]+/\1[SECRET]/g'
    echo 's/((^|[^A-Za-z])(PIN|[Pp]ass[ -]?code)([ ]*[:=]|[ ]+is)?[ ]*)[0-9]{4,8}/\1[SECRET]/g; s/([A-Z0-9]{5}-){4}[A-Z0-9]{5}/[SECRET]/g'
    echo 's/[+][1-9][0-9]{0,2}[ .(-][0-9() .-]{6,16}[0-9]/[PHONE]/g; s/[+][1-9][0-9]{9,13}/[PHONE]/g'
    echo 's/(^|[^0-9A-Za-z.:\/+-])(\(0[0-9]{2,4}\)[ -]?|0[1-9][0-9]{1,3}[ -]?)[0-9]{3,4}[ -]?[0-9]{3,4}($|[^0-9A-Za-z:-])/\1[PHONE]\3/g'
    echo 's/(^|[^0-9A-Za-z.:\/+-])(\([0-9]{3}\)[ ]?|([1][ -])?[0-9]{3}-)[0-9]{3}-[0-9]{4}($|[^0-9A-Za-z:-])/\1[PHONE]\4/g'
    echo 's#(/Users|/home|/run/media|/media)/[^/ :"]+/[^:"<>|]*#\1/[USER]/[path]#g'
    echo 's#(/Users|/home|/run/media|/media)/[^/ :"]+#\1/[USER]#g'
    echo 's#([A-Za-z]:\\Users\\)[^:"<>|]*#\1[USER]\\[path]#g'
    echo 's#~/[^:"<>|]*#~/[path]#g'
    echo 's#([/\\])[^]/\\:"<>| ][^/\\:"<>|]*\.(pdf|docx?|odt|rtf|xlsx?|ods|csv|pptx?|jpe?g|JPE?G|heic|HEIC|mov|MOV|mp4|eml|msg|pst|vcf)#\1[file].\2#g'
    echo 's#(Vault|Prepared|Protected|Recovered)([/\\])[^:"<>|]*#\1\2[PRIVATE]#g'
    echo 's/([0-9A-Fa-f]{1,2}[:-]){5}[0-9A-Fa-f]{1,2}/[MAC]/g'
    echo 's/([0-9A-Fa-f]{1,4}:)+(:[0-9A-Fa-f]{1,4})+(%[A-Za-z0-9]+)?/[IPv6]/g'
    echo 's/[0-9A-Fa-f]{0,4}::[0-9A-Fa-f:]*[0-9A-Fa-f](%[A-Za-z0-9]+)?/[IPv6]/g'
    echo 's/([0-9A-Fa-f]{1,4}:){7}[0-9A-Fa-f]{1,4}/[IPv6]/g'
    echo 's/([0-9]{1,3}\.){3}[0-9]{1,3}/[IP]/g'
    echo 's/(Serial Number[^:]*|Serial No|SerialNumber|Hardware UUID|Provisioning UDID|UDID|UniqueDeviceID|Machine ID|Product ID)([ ]*[:=][ ]*).*/\1\2[SERIAL]/'
    echo 's/(SSID|Current Wi-Fi Network|Profile|ESSID|ssid|Host Name|Registered Owner|Registered Organization|DeviceName|PhoneNumber)([ ]*[:=][ ]*).*/\1\2[PRIVATE]/'
    echo 's/^[^:]+:802-11-wireless$/[WIFI]:802-11-wireless/; s/^(([A-Za-z0-9_.-]+:)?(wifi|802-11-wireless):connect[^:]*:).*/\1[WIFI]/'
    echo "/$wf$wstate/!s/($wf).*/\\1[WIFI]/"
    echo 's/(wifi[ ]+connected[ ]+).*/\1[WIFI]/'
    echo "s/(connected to )'[^']*'/\\1'[WIFI]'/"
    echo 's/^([ *]*\[MAC\][ ]+)[^ ].*[^ ]([ ]+Infra )/\1[WIFI]\2/'
    # a short word only when it stands alone ("Ann", not "Annual"); twice, because two in a row share the space between them
    echo "$words" | while IFS= read -r w; do
      [ -n "$w" ] || continue; e=$(esc "$w")
      if [ ${#w} -ge 5 ]; then echo "s/$e/[PRIVATE]/g"
      else for i in 1 2; do echo "s/(^|[^A-Za-z0-9])$e(\$|[^A-Za-z0-9])/\\1[PRIVATE]\\2/g"; done; fi
    done
  } > "$script"
  # Wi-Fi names listed under a heading (system_profiler, networksetup -listpreferredwirelessnetworks)
  wifi_blocks='{ line = $0; ind = match(line, /[^ \t]/) - 1 }
    inb && ind >= 0 && ind <= hind { inb = 0 }
    inb && ind >= 0 { if (child < 0) child = ind
      if (ind == child) { if (pref) line = substr(line, 1, ind) "[WIFI]"
                          else if (line ~ /:[ \t]*$/ && line !~ /: /) line = substr(line, 1, ind) "[WIFI]:" } }
    after_serial { line = substr(line, 1, ind) "[SERIAL]" } { after_serial = (line ~ /^[ \t]*(SerialNumber|IdentifyingNumber)[ \t]*$/) }
    line ~ /^[ \t]*(Current Network Information|Other Local Wi-Fi Networks|Preferred networks on [^ ]+):[ \t]*$/ {
      inb = 1; hind = ind; child = -1; pref = (line ~ /Preferred networks/) }
    { print line }'
  if ! LC_ALL=C sed -E -f "$script" "$REPORT" 2>/dev/null | awk "$wifi_blocks" > "$OUT" 2>/dev/null || [ ! -s "$OUT" ]; then
    rm -f "$script" "$OUT"; say "Could not make a private copy. Nothing was sent."; exit 1
  fi
  rm -f "$script"
  say "Python 3 was not found, so only a basic privacy clean was done. Check the copy before sharing it."
fi

say "Private copy for the AI: Reports/ai-safe/$(basename "$OUT")"
echo "$OUT"
