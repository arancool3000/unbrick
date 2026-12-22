#!/bin/bash
# Unbrick apps fixer for the Mac: everyday app and feature repairs. bash 3.2 (the Mac's own bash).
#
#   sudo bash apps-mac.sh [auto|scan|ask] [--only a,b] [--force a,b] [--no-report]
#   sudo bash apps-mac.sh undo [last|<run id>]
#   bash apps-mac.sh list
#
# Areas: browsers proxy printers audio bluetooth wifi search shell iconcache startup clock
# Each area detects first, fixes only when the problem is there (or it is named in --force), then checks again.
# Every change is logged before it is made (Quarantine/apps/<run>/restore.log); "undo" reverses a whole run.

OS=mac
SELF_NAME=apps-mac.sh
HERE=$(cd "$(dirname "$0")" 2>/dev/null && pwd)
STICK=${UNBRICK_STICK:-$(cd "$HERE/../../.." 2>/dev/null && pwd)}
. "$HERE/apps-common.sh" || { echo "  WARNING: apps: a file is missing from the stick (apps-common.sh). Rebuild or re-copy the stick."; exit 3; }
export LC_ALL=C
PATH=/usr/bin:/bin:/usr/sbin:/sbin:/usr/libexec:$PATH

MODE=auto; ONLY=""; FORCE=""; REPORT_ON=1; ACTION=run; UNDO_ID=last
while [ $# -gt 0 ]; do
  case "$1" in
    auto|scan|ask) MODE=$1 ;;
    undo) ACTION=undo; [ -n "$2" ] && { UNDO_ID=$2; shift; } ;;
    list) ACTION=list ;;
    --only) ONLY=$2; shift ;;
    --force) FORCE=$2; shift ;;
    --no-report) REPORT_ON=0 ;;
    *) echo "  SKIPPED apps: unknown option ignored." ;;
  esac
  shift
done

mkdir -p "$STICK/Reports/details" 2>/dev/null && DLOG="$STICK/Reports/details/apps-mac-$STAMP.log"
{ : >>"$DLOG"; } 2>/dev/null || DLOG=/dev/null
REPORT=""; [ $REPORT_ON = 1 ] && REPORT="$STICK/Reports/apps-mac-$STAMP.txt" && { { : >>"$REPORT"; } 2>/dev/null || REPORT=""; }

if [ "$ACTION" = list ]; then
  ls -1 "$STICK/Quarantine/apps" 2>/dev/null | grep '^mac-' | while read -r r; do
    [ -f "$STICK/Quarantine/apps/$r/UNDONE" ] && s="already undone" || s="can be undone"
    echo "  $r  ($(grep -c . "$STICK/Quarantine/apps/$r/restore.log" 2>/dev/null) change(s), $s)"
  done; exit 0
fi

IS_ROOT=0; [ "$(id -u)" = 0 ] && IS_ROOT=1
if [ $IS_ROOT = 0 ] && [ "$MODE" != scan ]; then
  _ln "  SKIPPED apps: needs administrator rights to repair (run it with sudo). Checking only."
  MODE=scan
fi

CUID=$(stat -f %u /dev/console 2>/dev/null); [ "$CUID" = 0 ] && CUID=""   # the person at the screen
[ $IS_ROOT = 0 ] && CUID=$(id -u)
CHOME=""; [ -n "$CUID" ] && CHOME=$(home_of_uid "$CUID")

as_user() {  # as_user UID cmd...   runs in that person's login session
  local u=$1; shift
  if [ "$(id -u)" = "$u" ]; then "$@" 2>>"$DLOG"; return $?; fi
  launchctl asuser "$u" sudo -u "#$u" "$@" 2>>"$DLOG"
}

have_python() {   # /usr/bin/python3 is only a stub until Apple's developer tools are installed
  local p; p=$(command -v python3) || return 1
  if [ "$p" = /usr/bin/python3 ]; then xcode-select -p >/dev/null 2>&1 || return 1; fi
  return 0
}

recent_crashes() {  # recent_crashes NAME -> number of crash reports in the last 7 days
  local n=0 d
  for d in /Library/Logs/DiagnosticReports ${CHOME:+"$CHOME/Library/Logs/DiagnosticReports"}; do
    [ -d "$d" ] || continue
    n=$((n + $(find "$d" -maxdepth 2 -type f -mtime -7 \( -name "$1-*.ips" -o -name "$1_*.crash" -o -name "$1-*.crash" \) 2>/dev/null | grep -c .)))
  done
  echo $n
}

undo_os() {  # TYPE a b c d run_dir
  undo_cups "$@"; local r=$?; [ $r -ne 3 ] && return $r
  case "$1" in
    PROXY_ON) q networksetup "-set${3}state" "$2" on ;;
    MAC_VOLUME) as_user "$2" osascript -e "set volume output volume $3" >/dev/null; [ "$4" = true ] && as_user "$2" osascript -e "set volume with output muted" >/dev/null; return 0 ;;
    MAC_WIFI_OFF) q networksetup -setairportpower "$2" off ;;
    MDUTIL_OFF) q mdutil -i off "$2" >/dev/null ;;
    LAUNCHCTL_ENABLE) q launchctl enable "$2/$3" ;;
    MAC_NTP_OFF) q systemsetup -setusingnetworktime off >/dev/null ;;
    *) return 1 ;;
  esac
}

if [ "$ACTION" = undo ]; then
  if [ $IS_ROOT = 0 ]; then _ln "  WARNING: undo: needs administrator rights (run it with sudo)."; exit 2; fi
  do_undo "$UNDO_ID"; rc=$?; summary >/dev/null; exit $rc
fi

_ln "=== Apps and features (Mac), $(date '+%d %b %Y %H:%M'), mode: $MODE ==="
check_area_names "browsers proxy printers audio bluetooth wifi search shell iconcache startup clock"

MANAGED=no
profiles status -type enrollment 2>/dev/null | grep -qi "MDM enrollment: Yes" && MANAGED=yes

# ---------------------------------------------------------------- browsers

check_browsers() {
  want browsers || return 0
  local act=scan extra="" out line
  if ! have_python; then
    skipped browsers "the browser profile check needs Python 3 (open Terminal and type: xcode-select --install). Proxy and policy checks still ran."
    # without Python: still catch browser policies forced by a configuration profile
    if ls /Library/Managed\ Preferences/com.google.Chrome.plist /Library/Managed\ Preferences/*/com.google.Chrome.plist /Library/Managed\ Preferences/com.microsoft.Edge.plist >/dev/null 2>&1 && [ $MANAGED = no ]; then
      warn browsers "a configuration profile controls Chrome or Edge. Normal for work, school or parental controls; if it is none of those, look for one you didn't add in System Settings > Privacy & Security > Profiles."
    fi
    return 0
  fi
  local nowrite=0 args; args=()
  if [ "$MODE" = auto ]; then
    if [ -z "$NO_WRITE" ] && ensure_run; then act=fix; args=(--run-dir "$RUN_DIR"); else nowrite=1; fi
  fi
  forced browsers && args=("${args[@]}" --force)
  local h homes oifs=$IFS; homes=(); IFS=:; for h in ${APPS_HOMES:-}; do homes=("${homes[@]}" --home "$h"); done; IFS=$oifs   # limit to some home folders
  out=$(python3 -I "$HERE/browsers.py" $act "${args[@]}" "${homes[@]}" --managed $MANAGED 2>>"$DLOG")
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    _ln "$line"
    case "$line" in *" FOUND "*) APPS_FOUND=$((APPS_FOUND+1));; *" FIXED "*) APPS_FIXED=$((APPS_FIXED+1));; *"WARNING:"*) APPS_LEFT=$((APPS_LEFT+1));; esac
  done <<EOF
$out
EOF
  if [ $nowrite = 1 ] && echo "$out" | grep -q " FOUND "; then
    warn browsers "the stick can't be written to, so the browser problems above were not fixed (there is nowhere to keep the backup)."
  fi
  if [ "$MODE" = ask ] && echo "$out" | grep -q " FOUND "; then
    if may_fix browsers "Reset the affected browser profiles (bookmarks, passwords and history are kept)?" && ensure_run; then
      python3 -I "$HERE/browsers.py" fix --run-dir "$RUN_DIR" --managed $MANAGED "${homes[@]}" 2>>"$DLOG" | grep -v " FOUND " | while IFS= read -r line; do _ln "$line"; done
    fi
  fi
}

# ---------------------------------------------------------------- proxy

port_open() { tmo 4 /bin/bash -c 'exec 3<>"/dev/tcp/$1/$2"' _ "$1" "$2" >/dev/null 2>&1; }   # as arguments, so a setting can never run as a command

check_proxy() {
  want proxy || return 0
  local svc kind out en h p url bad="" alive="" away="" n=0
  while IFS= read -r svc; do
    case "$svc" in ""|"An asterisk"*|\**) continue;; esac
    for kind in webproxy securewebproxy socksfirewallproxy; do
      out=$(networksetup "-get$kind" "$svc" 2>/dev/null)
      en=$(echo "$out" | awk -F': ' '/^Enabled:/{print $2}'); [ "$en" = Yes ] || continue
      h=$(echo "$out" | awk -F': ' '/^Server:/{print $2}'); p=$(echo "$out" | awk -F': ' '/^Port:/{print $2}')
      if port_open "$h" "${p:-80}" && ! forced proxy; then alive="$alive $h:$p"; elif is_local "$h" || forced proxy; then bad="$bad|$svc;$kind"; else away="$away $h:$p"; fi
    done
    out=$(networksetup -getautoproxyurl "$svc" 2>/dev/null)
    if echo "$out" | grep -q "^Enabled: Yes"; then
      url=$(echo "$out" | awk -F': ' '/^URL:/{print $2}'); h=$(echo "$url" | sed -E 's#^[a-zA-Z]+://([^/:]+).*#\1#')
      case "$h" in localhost|127.*) if forced proxy; then bad="$bad|$svc;autoproxy"; else alive="$alive pac:$h"; fi ;;
        *) if forced proxy; then bad="$bad|$svc;autoproxy"; else alive="$alive script-from:$h"; fi ;; esac
    fi
  done <<EOF
$(networksetup -listallnetworkservices 2>/dev/null)
EOF
  [ -n "$away" ] && warn proxy "a proxy is set that can't be reached from here ($(echo $away | tr ' ' '\n' | sort -u | tr '\n' ' ' | sed 's/ $//')). It was left alone, because work and school proxies only answer on their own network or VPN. If it isn't yours, switch it off in System Settings > Network > Details > Proxies."
  if [ -z "$bad" ]; then
    [ -n "$away" ] && return 0
    if [ -n "$alive" ]; then ok proxy "a proxy is set ($(echo $alive | tr ' ' '\n' | sort -u | tr '\n' ' ' | sed 's/ $//')). Normal for work, school, a VPN or an ad blocker. If it is none of those, switch it off in System Settings > Network > Details > Proxies."
    else ok proxy "no proxy set; connections go straight out"; fi
    return 0
  fi
  found proxy "$(echo "$bad" | tr '|' '\n' | grep -c .) proxy setting(s) that don't answer or that you asked to switch off"
  may_fix proxy "Switch those proxy settings off (they can be switched back with undo)?" || return 0
  need_run proxy || return 0
  local item
  for item in $(echo "$bad" | tr '|' '\n' | sed 's/ /%20/g'); do
    svc=$(echo "${item%;*}" | sed 's/%20/ /g'); kind=${item##*;}
    record PROXY_ON "$svc" "$kind" || break
    q networksetup "-set${kind}state" "$svc" off && n=$((n+1))
  done
  bad2=0
  for item in $(echo "$bad" | tr '|' '\n' | sed 's/ /%20/g'); do
    svc=$(echo "${item%;*}" | sed 's/%20/ /g'); kind=${item##*;}
    if [ "$kind" = autoproxy ]; then networksetup -getautoproxyurl "$svc" 2>/dev/null | grep -q "^Enabled: Yes" && bad2=1
    else networksetup "-get$kind" "$svc" 2>/dev/null | grep -q "^Enabled: Yes" && bad2=1; fi
  done
  [ $bad2 = 0 ] && fixed proxy "$n proxy setting(s) switched off; undo switches them back on" \
                || warn proxy "a proxy setting came back. A configuration profile or app may be setting it: check System Settings > Privacy & Security > Profiles."
}

# ---------------------------------------------------------------- audio

check_audio() {
  want audio || return 0
  if [ -z "$CUID" ]; then skipped audio "no one is logged in at the screen"; return 0; fi
  local vs vol muted crashes dev problem=""
  vs=$(as_user "$CUID" osascript -e 'get volume settings')
  vol=$(echo "$vs" | sed -n 's/.*output volume:\([0-9]*\).*/\1/p'); muted=$(echo "$vs" | sed -n 's/.*output muted:\([a-z]*\).*/\1/p')
  crashes=$(recent_crashes coreaudiod)
  dev=$(tmo 30 system_profiler SPAudioDataType 2>/dev/null | grep -c "Default Output Device: Yes")
  if ! pgrep -x coreaudiod >/dev/null 2>&1; then problem="the sound service (coreaudiod) is not running"
  elif [ "$dev" = 0 ]; then problem="no speaker or headphone output is chosen"
  elif [ "$crashes" -ge 2 ]; then problem="the sound service crashed $crashes times this week"
  elif [ "$muted" = true ]; then problem="sound is muted"
  elif [ "$vol" = 0 ]; then problem="the volume is at zero"
  fi
  if [ -z "$problem" ] && ! forced audio; then ok audio "sound service running, output chosen, volume ${vol:-?}%"; return 0; fi
  [ -n "$problem" ] && found audio "$problem"
  may_fix audio "Repair sound (restart the sound service, unmute)?" || return 0
  need_run audio || return 0
  if [ "$muted" = true ] || [ "$vol" = 0 ]; then
    record MAC_VOLUME "$CUID" "${vol:-50}" "${muted:-false}" || return 0
    as_user "$CUID" osascript -e 'set volume without output muted' >/dev/null
    [ "$vol" = 0 ] && as_user "$CUID" osascript -e 'set volume output volume 50' >/dev/null
  fi
  case "$problem" in *coreaudiod*|*output*|*crashed*|"") q killall coreaudiod; sleep 4 ;; esac
  vs=$(as_user "$CUID" osascript -e 'get volume settings'); muted=$(echo "$vs" | sed -n 's/.*output muted:\([a-z]*\).*/\1/p')
  dev=$(tmo 30 system_profiler SPAudioDataType 2>/dev/null | grep -c "Default Output Device: Yes")
  if pgrep -x coreaudiod >/dev/null 2>&1 && [ "$dev" -gt 0 ] && [ "$muted" != true ]; then fixed audio "sound service restarted, output chosen, not muted"
  else warn audio "sound is still missing. Open System Settings > Sound > Output and pick your speakers; if none are listed, restart the Mac."; fi
}

# ---------------------------------------------------------------- bluetooth

check_bluetooth() {
  want bluetooth || return 0
  local sp crashes problem=""
  sp=$(tmo 30 system_profiler SPBluetoothDataType 2>/dev/null)
  if [ -z "$sp" ]; then skipped bluetooth "Bluetooth information isn't available on this Mac"; return 0; fi
  crashes=$(recent_crashes bluetoothd)
  if echo "$sp" | grep -qiE "State: Off|Bluetooth Power: Off"; then
    forced bluetooth || { ok bluetooth "Bluetooth is turned off (turn it on in Control Centre if you need it)"; return 0; }
  fi
  if ! pgrep -x bluetoothd >/dev/null 2>&1; then problem="the Bluetooth service is not running"
  elif ! echo "$sp" | grep -qiE "Address:|Chipset:"; then problem="the Bluetooth service can't see the Bluetooth chip"
  elif [ "$crashes" -ge 2 ]; then problem="the Bluetooth service crashed $crashes times this week"; fi
  if [ -z "$problem" ] && ! forced bluetooth; then ok bluetooth "Bluetooth running and sees its chip"; return 0; fi
  [ -n "$problem" ] && found bluetooth "$problem"
  may_fix bluetooth "Restart Bluetooth (paired devices are kept)?" || return 0
  q pkill -x bluetoothd; sleep 5
  sp=$(tmo 30 system_profiler SPBluetoothDataType 2>/dev/null)
  if pgrep -x bluetoothd >/dev/null 2>&1 && echo "$sp" | grep -qiE "Address:|Chipset:"; then fixed bluetooth "Bluetooth restarted; paired devices kept"
  else warn bluetooth "Bluetooth still isn't working. Shut the Mac down fully (not restart), wait 30 seconds and start it again."; fi
}

# ---------------------------------------------------------------- Wi-Fi

check_wifi() {
  want wifi || return 0
  local dev pw ip online=no
  dev=$(networksetup -listallhardwareports 2>/dev/null | awk '/Hardware Port: (Wi-Fi|AirPort)/{getline; print $2; exit}')
  if [ -z "$dev" ]; then skipped wifi "this Mac has no Wi-Fi"; return 0; fi
  pw=$(networksetup -getairportpower "$dev" 2>/dev/null | awk '{print $NF}')
  route -n get default >/dev/null 2>&1 && online=yes
  ip=$(ipconfig getifaddr "$dev" 2>/dev/null)
  if [ "$pw" = Off ]; then
    if [ $online = yes ] && ! forced wifi; then ok wifi "Wi-Fi is off, but this Mac is online another way"; return 0; fi
    found wifi "Wi-Fi is switched off and this Mac is offline"
    may_fix wifi "Turn Wi-Fi on?" || return 0
    need_run wifi || return 0
    record MAC_WIFI_OFF "$dev" || return 0; q networksetup -setairportpower "$dev" on; sleep 12
  elif [ -n "$ip" ] && ! forced wifi; then ok wifi "Wi-Fi on and connected"; return 0
  elif [ $online = yes ] && ! forced wifi; then ok wifi "Wi-Fi on; this Mac is online another way"; return 0
  else
    found wifi "Wi-Fi is on but not connected"
    may_fix wifi "Restart Wi-Fi (saved networks are kept)?" || return 0
    q networksetup -setairportpower "$dev" off; sleep 3; q networksetup -setairportpower "$dev" on; sleep 15
  fi
  ip=$(ipconfig getifaddr "$dev" 2>/dev/null)
  if [ -n "$ip" ]; then fixed wifi "Wi-Fi on and connected again (saved networks untouched)"
  else warn wifi "Wi-Fi is on but didn't join a network. Click the Wi-Fi icon and pick your network; if it asks for the password, it is on the router's label."; fi
}

# ---------------------------------------------------------------- Spotlight

check_search() {
  want search || return 0
  local st hit crashes
  st=$(mdutil -s / 2>/dev/null | tail -1)
  crashes=$(( $(recent_crashes mds) + $(recent_crashes mds_stores) + $(recent_crashes mdworker) ))
  case "$st" in
    *disabled*)
      if forced search; then
        found search "Spotlight indexing is switched off"
        may_fix search "Switch Spotlight indexing on?" || return 0; need_run search || return 0
        record MDUTIL_OFF / || return 0; q mdutil -i on / >/dev/null; fixed search "Spotlight indexing switched on; it builds its index in the background"
      else ok search "Spotlight indexing is switched off (on purpose?). Run with --force search to switch it on."; fi
      return 0 ;;
  esac
  hit=$(tmo 20 mdfind -onlyin /System/Applications "kMDItemFSName == 'Calculator.app'" 2>/dev/null | head -1)
  if [ -n "$hit" ] && [ "$crashes" -lt 3 ] && ! forced search; then ok search "Spotlight index answers searches"; return 0; fi
  [ -z "$hit" ] && found search "Spotlight can't find apps it should know about (its index is damaged)"
  [ "$crashes" -ge 3 ] && found search "Spotlight's indexer crashed $crashes times this week"
  may_fix search "Rebuild the Spotlight index (your files are not touched; searches are slower for a while)?" || return 0
  need_run search || return 0
  record NOTE "Spotlight index rebuilt; nothing to undo (the index is rebuilt from your files)" || return 0
  q mdutil -E / >/dev/null; [ -d /System/Volumes/Data ] && q mdutil -E /System/Volumes/Data >/dev/null
  sleep 5
  if mdutil -s / 2>/dev/null | grep -q "enabled"; then fixed search "Spotlight index is being rebuilt in the background (can take an hour); your files were not touched"
  else warn search "Spotlight could not start rebuilding. Restart the Mac and run this again."; fi
}

# ---------------------------------------------------------------- Finder, Dock, icon and thumbnail caches

check_shell() {
  want shell || return 0
  [ -n "$CHOME" ] || { skipped shell "no one is logged in at the screen"; return 0; }
  local app c f bad="" restart=""
  for app in Finder Dock SystemUIServer; do
    c=$(recent_crashes "$app")
    [ "$c" -ge 3 ] && { found shell "$app crashed $c times this week"; restart="$restart $app"; }
  done
  for f in com.apple.dock com.apple.finder com.apple.systemuiserver; do
    p="$CHOME/Library/Preferences/$f.plist"
    [ -f "$p" ] && ! plutil -lint "$p" >/dev/null 2>&1 && { found shell "the $f settings file is damaged"; bad="$bad $p"; }
  done
  if [ -z "$bad$restart" ] && ! forced shell; then ok shell "Finder and Dock not crashing; their settings files are fine"; return 0; fi
  may_fix shell "Repair Finder and the Dock (damaged settings files are kept in Quarantine)?" || return 0
  need_run shell || return 0
  for p in $bad; do qmove "$p"; done
  [ -n "$bad" ] && as_user "$CUID" killall cfprefsd
  FORCE="$FORCE,iconcache"
  for app in Dock Finder SystemUIServer; do as_user "$CUID" killall "$app" >/dev/null 2>&1; done
  sleep 4
  local left=0
  for p in $bad; do [ -f "$p" ] && ! plutil -lint "$p" >/dev/null 2>&1 && left=1; done
  if [ $left = 0 ] && pgrep -x Dock >/dev/null 2>&1; then
    fixed shell "Finder and Dock restarted$( [ -n "$bad" ] && echo '; damaged settings moved to Quarantine (Dock layout is back to the default; undo restores it)')"
  else warn shell "Finder or the Dock is still unwell. Log out and back in; if it keeps crashing, start in Safe Mode once."; fi
}

check_iconcache() {
  want iconcache || return 0
  forced iconcache || { ok iconcache "no icon problems reported (run with --force iconcache if icons look wrong or blank)"; return 0; }
  [ -n "$CUID" ] || { skipped iconcache "no one is logged in at the screen"; return 0; }
  may_fix iconcache "Rebuild the icon and thumbnail caches?" || return 0
  need_run iconcache || return 0
  local ucache n=0
  [ -d /Library/Caches/com.apple.iconservices.store ] && qrename /Library/Caches/com.apple.iconservices.store && n=$((n+1))
  ucache=$(as_user "$CUID" getconf DARWIN_USER_CACHE_DIR)
  if [ -n "$ucache" ]; then
    for d in "$ucache/com.apple.dock.iconcache" "$ucache/com.apple.iconservices"; do [ -e "$d" ] && qrename "$d" && n=$((n+1)); done
  fi
  as_user "$CUID" qlmanage -r cache >/dev/null 2>&1
  for app in Dock Finder; do as_user "$CUID" killall "$app" >/dev/null 2>&1; done
  sleep 3
  pgrep -x Dock >/dev/null 2>&1 && fixed iconcache "icon caches set aside ($n) and thumbnails reset; icons rebuild now and fully after a restart" \
                               || warn iconcache "the Dock didn't come back. Log out and back in."
}

# ---------------------------------------------------------------- start-up items (launchd), ranked by measured use

KEEP='^com\.apple\.|security|antivirus|malware|littlesnitch|objective-see|crowdstrike|sentinel|sophos|eset|norton|bitdefender|avast|kaspersky|backup|timemachine|driver|wacom|logi|razer|displaylink|karabiner|vpn|tailscale|wireguard|zscaler|jamf|kandji|mosyle|intune|keystone|update|1password|bitwarden|dropbox|onedrive|googledrive|icloud|unbrick'

cpu_secs() { echo "$1" | sed 's/\.[0-9]*$//' | awk -F'[:.-]' '{n=NF; s=0; m=1; for(i=n;i>0;i--){ if($i ~ /^[0-9]+$/){ s+=$i*m; m=(m==1?60:(m==60?3600:86400)) } } print s}'; }

check_startup() {
  want startup || return 0
  local f label dom pid t e cpu rss pct list="" n=0 heavy="" uid u home
  for f in /Library/LaunchAgents/*.plist /Library/LaunchDaemons/*.plist ${CHOME:+"$CHOME"/Library/LaunchAgents/*.plist}; do
    [ -f "$f" ] || continue
    label=$(PlistBuddy -c 'Print :Label' "$f" 2>/dev/null) || continue
    case "$f" in /Library/LaunchDaemons/*) dom=system;; *) [ -n "$CUID" ] || continue; dom=gui/$CUID;; esac
    pid=$(launchctl print "$dom/$label" 2>/dev/null | awk '$1=="pid" {print $3; exit}')
    [ -n "$pid" ] || continue
    t=$(ps -o time= -p "$pid" 2>/dev/null | tr -d ' '); e=$(ps -o etime= -p "$pid" 2>/dev/null | tr -d ' '); rss=$(ps -o rss= -p "$pid" 2>/dev/null | tr -d ' ')
    [ -n "$e" ] || continue
    cpu=$(cpu_secs "$t"); e=$(cpu_secs "$e"); [ "$e" -gt 0 ] || e=1
    pct=$(( cpu * 1000 / e ))   # tenths of a percent, average since it started
    list="$list$pct $((rss/1024)) $dom $label
"
  done
  list=$(echo "$list" | grep . | sort -rn)
  if [ -z "$list" ]; then ok startup "no third-party start-up items running"; return 0; fi
  _ln "  start-up items, heaviest first (average CPU since start, memory): $(echo "$list" | head -5 | awk '{printf "%s%s %.1f%% %dMB", (NR>1?", ":""), $4, $1/10, $2}')"
  while read -r pct rss dom label; do
    [ -n "$label" ] || continue
    echo "$label" | grep -qiE "$KEEP" && continue
    if [ "$pct" -ge "${APPS_HEAVY_PERMILLE:-50}" ] || [ "$rss" -ge "${APPS_HEAVY_MB:-1024}" ]; then heavy="$heavy $dom/$label"; fi
  done <<EOF
$list
EOF
  heavy=$(echo $heavy | tr ' ' '\n' | head -3 | tr '\n' ' ')
  if [ -z "$(echo $heavy)" ]; then ok startup "no start-up item uses enough CPU or memory to slow this Mac down"; return 0; fi
  if ! forced startup; then   # someone installed these for a reason (a server, a sync or work program), so only point them out
    ok startup "these run all the time and use a lot of CPU or memory: $(echo $heavy | sed 's#[a-z]*/[0-9]*/##g; s#system/##g'). Left on. If you don't need one, quit or uninstall its app, or look in System Settings > General > Login Items."
    return 0
  fi
  found startup "start-up item(s) using a lot of CPU or memory all the time: $(echo $heavy | sed 's#[a-z]*/[0-9]*/##g; s#system/##g')"
  may_fix startup "Stop them starting automatically (they stay installed; undo turns them back on)?" || return 0
  need_run startup || return 0
  for x in $heavy; do dom=${x%/*}; label=${x##*/}; record LAUNCHCTL_ENABLE "$dom" "$label"; q launchctl disable "$dom/$label" && n=$((n+1)); done
  local left=0
  for x in $heavy; do dom=${x%/*}; label=${x##*/}; launchctl print-disabled "$dom" 2>/dev/null | grep -F "\"$label\"" | grep -qE "=> (true|disabled)" || left=1; done
  [ $left = 0 ] && fixed startup "$n heavy start-up item(s) won't start automatically from the next start (still installed; undo turns them back on)" \
               || warn startup "some start-up items could not be switched off"
}

# ---------------------------------------------------------------- clock and time zone

check_clock() {
  want clock || return 0
  local ntp tz net now skew
  ntp=$(systemsetup -getusingnetworktime 2>/dev/null | awk -F': ' '{print $2}')
  tz=$(systemsetup -gettimezone 2>/dev/null | awk -F': ' '{print $2}')
  [ -n "$tz" ] || tz=$(readlink /etc/localtime 2>/dev/null | sed 's#.*zoneinfo/##')
  net=$(http_epoch https://www.apple.com); now=$(date -u +%s)
  skew=""; [ -n "$net" ] && skew=$(abs $((now-net)))
  if [ "$ntp" != Off ] && { [ -z "$skew" ] || [ "$skew" -lt 120 ]; } && ! forced clock; then
    ok clock "clock $( [ -n "$skew" ] && echo "is right (within ${skew}s of internet time)" || echo "not compared (offline)"), set automatically: ${ntp:-unknown}, time zone ${tz:-unknown}"
    return 0
  fi
  [ -n "$skew" ] && [ "$skew" -ge 120 ] && found clock "the clock is wrong by $((skew/60)) minute(s); websites and updates can fail because of it"
  [ "$ntp" = Off ] && found clock "set date and time automatically is switched off"
  may_fix clock "Switch automatic time on and correct the clock?" || return 0
  need_run clock || return 0
  [ "$ntp" = Off ] && { record MAC_NTP_OFF && q systemsetup -setusingnetworktime on >/dev/null; }
  tmo 25 sntp -sS time.apple.com >/dev/null 2>&1
  net=$(http_epoch https://www.apple.com); now=$(date -u +%s)
  if [ -z "$net" ]; then
    warn clock "the clock couldn't be compared because this Mac is offline. Check it once you're online."
  elif [ "$(abs $((now-net)))" -lt 120 ]; then
    fixed clock "automatic time on, clock correct (time zone ${tz:-unknown}; if the hour is wrong, pick your city in System Settings > General > Date & Time)"
  else warn clock "the clock could not be corrected. Open System Settings > General > Date & Time and switch on automatic time."; fi
}

# ---------------------------------------------------------------- run

check_browsers
check_proxy
check_printers "launchctl kickstart -k system/org.cups.cupsd"
check_audio
check_bluetooth
check_wifi
check_search
check_shell
check_iconcache
check_startup
check_clock
undo_hint
summary
[ -n "$RUN_DIR" ] && [ -d "$RUN_DIR" ] && [ ! -s "$RUN_DIR/restore.log" ] && { rm -f "$RUN_DIR/restore.log"; rmdir "$RUN_DIR/files" "$RUN_DIR" 2>/dev/null; }
[ $APPS_LEFT -gt 0 ] && exit 2
[ $APPS_FOUND -gt 0 ] && exit 1
exit 0
