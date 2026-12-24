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
  [ $IS_ROOT = 0 ] || [ "$(file_uid "$p")" = 0 ] || return 1      # never run a program anyone else can swap (Homebrew's) as administrator
  return 0
}

recent_crashes() {  # recent_crashes NAME AREA -> crash reports in the last 7 days, or since that area was last repaired
  local n=0 d m; m=$(look_back "$2")
  for d in /Library/Logs/DiagnosticReports ${CHOME:+"$CHOME/Library/Logs/DiagnosticReports"}; do
    [ -d "$d" ] || continue
    n=$((n + $(find "$d" -maxdepth 2 -type f -mmin "-$m" \( -name "$1-*.ips" -o -name "$1_*.crash" -o -name "$1-*.crash" \) 2>/dev/null | grep -c .)))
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
  do_undo "$UNDO_ID"; rc=$?; clean_dlog; exit $rc
fi

ALL="browsers proxy printers audio bluetooth wifi search shell iconcache startup clock"
_ln "Unbrick everyday fixes ($( [ $MODE = scan ] && echo "check only, nothing is changed" || echo "fix mode"))"
check_area_names "$ALL"
ICONS=no; forced iconcache && ICONS=yes
if [ $ICONS = yes ]; then plan "$ALL"; else plan "${ALL/iconcache /}"; fi      # there is nothing to look at for icons, only a rebuild when asked

MANAGED=no
profiles status -type enrollment 2>/dev/null | grep -qi "MDM enrollment: Yes" && MANAGED=yes

# ---------------------------------------------------------------- browsers

check_browsers() {
  want browsers || return 0
  if ! have_python; then
    skipped browsers "home page and search engine not checked: that needs Apple's free developer tools (open Terminal and type: xcode-select --install)"
    # without Python: still catch browser policies forced by a configuration profile
    if ls /Library/Managed\ Preferences/com.google.Chrome.plist /Library/Managed\ Preferences/*/com.google.Chrome.plist /Library/Managed\ Preferences/com.microsoft.Edge.plist >/dev/null 2>&1 && [ $MANAGED = no ]; then
      warn browsers "a configuration profile controls Chrome or Edge. Normal for work, school or parental controls; if it is none of those, look for one you didn't add in System Settings > Privacy & Security > Profiles."
    fi
    return 0
  fi
  check_browser_profiles --managed $MANAGED
}

# ---------------------------------------------------------------- proxy

check_proxy() {
  want proxy || return 0
  local svc kind out en h p url bad="" alive="" away="" script="" n=0
  while IFS= read -r svc; do
    case "$svc" in ""|"An asterisk"*|\**) continue;; esac
    for kind in webproxy securewebproxy socksfirewallproxy; do
      out=$(networksetup "-get$kind" "$svc" 2>/dev/null)
      en=$(echo "$out" | awk -F': ' '/^Enabled:/{print $2}'); [ "$en" = Yes ] || continue
      h=$(echo "$out" | awk -F': ' '/^Server:/{print $2}'); p=$(echo "$out" | awk -F': ' '/^Port:/{print $2}')
      if answers "$h" "${p:-80}" && ! forced proxy; then alive="$alive $h:$p"; elif is_local "$h" || forced proxy; then bad="$bad|$svc;$kind"; else away="$away $h:$p"; fi
    done
    out=$(networksetup -getautoproxyurl "$svc" 2>/dev/null)
    if echo "$out" | grep -q "^Enabled: Yes"; then
      url=$(echo "$out" | awk -F': ' '/^URL:/{print $2}'); h=$(echo "$url" | sed -E 's#^[a-zA-Z]+://([^/:]+).*#\1#')
      case "$h" in localhost|127.*) if forced proxy; then bad="$bad|$svc;autoproxy"; else alive="$alive pac:$h"; fi ;;
        *) if forced proxy; then bad="$bad|$svc;autoproxy"; elif [ $MANAGED = yes ]; then alive="$alive script-from:$h"; else script="$h"; fi ;; esac
    fi
  done <<EOF
$(networksetup -listallnetworkservices 2>/dev/null)
EOF
  [ -n "$away" ] && warn proxy "a proxy is set that can't be reached from here ($(echo $away | tr ' ' '\n' | sort -u | tr '\n' ' ' | sed 's/ $//')), so it was left alone. If it is from work or school, join their network or VPN; if it isn't yours, switch it off in System Settings > Network > Details > Proxies."
  # on a Mac nobody manages, a proxy script from the internet is how some viruses read what you browse
  [ -n "$script" ] && warn proxy "all browsing goes through a proxy script from $script. If your work, school or VPN didn't set that, switch it off in System Settings > Network > Details > Proxies, then run the virus scan."
  if [ -z "$bad" ]; then
    [ -n "$away$script" ] && return 0
    if [ -n "$alive" ]; then ok proxy "a proxy is set ($(echo $alive | tr ' ' '\n' | sort -u | tr '\n' ' ' | sed 's/ $//')). Normal for work, school, a VPN or an ad blocker. If it is none of those, switch it off in System Settings > Network > Details > Proxies."
    else ok proxy "no proxy set; connections go straight out"; fi
    return 0
  fi
  if forced proxy; then found proxy "$(some "$(echo "$bad" | tr '|' '\n' | grep -c .)" "proxy setting") to switch off, as you asked"
  else found proxy "a proxy that doesn't answer is set, so apps can't reach the internet"; fi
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
  [ $bad2 = 0 ] && fixed proxy "$(some $n "proxy setting") switched off" \
                || warn proxy "a proxy setting came back. A configuration profile or app may be setting it: check System Settings > Privacy & Security > Profiles."
}

# ---------------------------------------------------------------- audio

check_audio() {
  want audio || return 0
  if [ -z "$CUID" ]; then skipped audio "no one is logged in at the screen"; return 0; fi
  local vs vol muted crashes sp problem="" quiet=""
  vs=$(as_user "$CUID" osascript -e 'get volume settings')
  vol=$(echo "$vs" | sed -n 's/.*output volume:\([0-9]*\).*/\1/p'); muted=$(echo "$vs" | sed -n 's/.*output muted:\([a-z]*\).*/\1/p')
  crashes=$(recent_crashes coreaudiod audio)
  if ! pgrep -x coreaudiod >/dev/null 2>&1; then problem="the sound service (coreaudiod) is not running"
  elif ! output_chosen; then problem="no speaker or headphone output is chosen"
  elif [ "$crashes" -ge 2 ]; then problem="the sound service crashed $crashes times this week"
  elif [ "$muted" = true ]; then quiet="muted"
  elif [ "$vol" = 0 ]; then quiet="turned down to zero"
  fi
  if [ -n "$quiet" ]; then      # most people mute on purpose, so nobody is surprised by sound: only on request
    if [ "$MODE" = ask ] || forced audio; then problem="sound is $quiet"
    else ok audio "sound works, but it is $quiet. It was left like that; use the volume keys to turn it up"; return 0; fi
  fi
  if [ -z "$problem" ] && ! forced audio; then ok audio "sound works and an output is chosen"; return 0; fi
  [ -n "$problem" ] && found audio "$problem"
  may_fix audio "Repair sound (restart the sound service, unmute)?" || return 0
  need_run audio || return 0
  if [ -n "$quiet" ]; then
    record MAC_VOLUME "$CUID" "${vol:-50}" "${muted:-false}" || return 0
    as_user "$CUID" osascript -e 'set volume without output muted' >/dev/null
    [ "$vol" = 0 ] && as_user "$CUID" osascript -e 'set volume output volume 50' >/dev/null
  fi
  case "$problem" in *coreaudiod*|*output*|*crashed*|"") q killall coreaudiod; wait_for 6 sound_back; mark_done audio ;; esac
  if ! sound_back; then warn audio "sound is still missing. Open System Settings > Sound > Output and pick your speakers; if none are listed, restart the Mac."
  elif [ -n "$quiet" ]; then fixed audio "sound is on again"
  elif [ "$muted" = true ] || [ "$vol" = 0 ]; then fixed audio "sound works again. It is still muted or at zero, as before; use the volume keys to turn it up"
  else fixed audio "sound works again"; fi
}
output_chosen() {  # no answer counts as yes: never repair on a question that failed
  local x; x=$(tmo 30 system_profiler -xml SPAudioDataType 2>/dev/null | tr -d ' \n\t')      # the xml reads the same in every language
  case "$x" in ""|*coreaudio_default_audio_output_device\</key\>\<string\>spaudio_yes*) return 0;; esac
  x=$(tmo 30 system_profiler SPAudioDataType 2>/dev/null)
  case "$x" in ""|*"Default Output Device: Yes"*) return 0;; esac
  return 1
}
sound_back() { pgrep -x coreaudiod >/dev/null 2>&1 && output_chosen; }

# ---------------------------------------------------------------- bluetooth

bt_info() { tmo 30 system_profiler -xml SPBluetoothDataType 2>/dev/null | tr -d ' \n\t'; }      # the xml reads the same in every language
has_chip() { echo "$1" | grep -qiE '([0-9A-F]{2}[:-]){5}[0-9A-F]{2}|chipset'; }
bt_back() { pgrep -x bluetoothd >/dev/null 2>&1 && has_chip "$(bt_info)"; }
check_bluetooth() {
  want bluetooth || return 0
  local sp crashes problem=""
  sp=$(bt_info)
  if [ -z "$sp" ]; then skipped bluetooth "Bluetooth information isn't available on this Mac"; return 0; fi
  crashes=$(recent_crashes bluetoothd bluetooth)
  if echo "$sp" | grep -qiE '(controller_state|general_power)</key><string>attrib_off'; then
    forced bluetooth || { ok bluetooth "Bluetooth is turned off (turn it on in Control Centre if you need it)"; return 0; }
  fi
  if ! pgrep -x bluetoothd >/dev/null 2>&1; then problem="the Bluetooth service is not running"
  elif ! has_chip "$sp"; then problem="the Bluetooth service can't see the Bluetooth chip"
  elif [ "$crashes" -ge 2 ]; then problem="the Bluetooth service crashed $crashes times this week"; fi
  if [ -z "$problem" ] && ! forced bluetooth; then ok bluetooth "Bluetooth is working"; return 0; fi
  [ -n "$problem" ] && found bluetooth "$problem"
  may_fix bluetooth "Restart Bluetooth (paired devices are kept)?" || return 0
  q pkill -x bluetoothd; sleep 2; wait_for 4 bt_back; mark_done bluetooth
  if bt_back; then fixed bluetooth "Bluetooth restarted; paired devices kept"
  else warn bluetooth "Bluetooth still isn't working. Shut the Mac down fully (not restart), wait 30 seconds and start it again."; fi
}

# ---------------------------------------------------------------- Wi-Fi

cut_by_unbrick() {  # Live protection switches Wi-Fi off during an attack; that must not be undone here
  tr -d ' \n' 2>/dev/null <"/Library/Application Support/Unbrick/behaviour/state.json" | grep -q '"network_off":\[{' && return 0
  [ -n "$(find "$STICK/Reports/alerts.log" -mtime -1 2>/dev/null)" ] && tail -1 "$STICK/Reports/alerts.log" | grep -q "Wi-Fi switched off"
}
check_wifi() {
  want wifi || return 0
  local dev pw ip online=no
  dev=$(networksetup -listallhardwareports 2>/dev/null | awk '/Hardware Port: (Wi-Fi|AirPort)/{getline; print $2; exit}')
  if [ -z "$dev" ]; then skipped wifi "this Mac has no Wi-Fi"; return 0; fi
  pw=$(networksetup -getairportpower "$dev" 2>/dev/null | awk '{print $NF}')
  route -n get default >/dev/null 2>&1 && online=yes
  ip=$(ipconfig getifaddr "$dev" 2>/dev/null)
  if [ "$pw" = Off ] && cut_by_unbrick; then
    warn wifi "Unbrick switched Wi-Fi off because a program was attacking this Mac, so it was left off. Run Repair first; after that, switch Wi-Fi on from the menu bar."; return 0
  fi
  if [ "$pw" = Off ]; then
    if [ $online = yes ] && ! forced wifi; then ok wifi "Wi-Fi is off, but this Mac is online another way"; return 0; fi
    found wifi "Wi-Fi is switched off and this Mac is offline"
    may_fix wifi "Turn Wi-Fi on?" || return 0
    need_run wifi || return 0
    record MAC_WIFI_OFF "$dev" || return 0; q networksetup -setairportpower "$dev" on
    note "Waiting for Wi-Fi to connect..."; wait_for 15 ipconfig getifaddr "$dev"
  elif [ -n "$ip" ] && ! forced wifi; then ok wifi "Wi-Fi on and connected"; return 0
  elif [ $online = yes ] && ! forced wifi; then ok wifi "Wi-Fi on; this Mac is online another way"; return 0
  else
    found wifi "Wi-Fi is on but not connected"
    may_fix wifi "Restart Wi-Fi (saved networks are kept)?" || return 0
    note "Restarting Wi-Fi. This takes a few seconds..."
    q networksetup -setairportpower "$dev" off; sleep 3; q networksetup -setairportpower "$dev" on; wait_for 15 ipconfig getifaddr "$dev"
  fi
  ip=$(ipconfig getifaddr "$dev" 2>/dev/null)
  if [ -n "$ip" ]; then fixed wifi "Wi-Fi on and connected again (saved networks untouched)"
  else warn wifi "Wi-Fi is on but didn't join a network. Click the Wi-Fi icon and pick your network; if it asks for the password, it is on the router's label."; fi
}

# ---------------------------------------------------------------- Spotlight

spot_on() { mdutil -s / 2>/dev/null | grep -q enabled; }
check_search() {
  want search || return 0
  local st hit crashes
  st=$(mdutil -s / 2>/dev/null | tail -1)
  crashes=$(( $(recent_crashes mds search) + $(recent_crashes mds_stores search) ))
  case "$st" in
    *disabled*)
      if forced search; then
        found search "Spotlight indexing is switched off"
        may_fix search "Switch Spotlight indexing on?" || return 0; need_run search || return 0
        record MDUTIL_OFF / || return 0; q mdutil -i on / >/dev/null; mark_done search; fixed search "Spotlight indexing switched on. It builds its index in the background"
      else ok search "Spotlight search is switched off on this Mac, so it was left off"; fi
      return 0 ;;
  esac
  if ! forced search && [ $(( $(date +%s) - $(last_done search) )) -lt 86400 ]; then
    ok search "the Spotlight index was rebuilt in the last day; it can take a few hours before every search works"; return 0
  fi
  hit=$(tmo 20 mdfind -onlyin /System/Applications "kMDItemFSName == 'Calculator.app'" 2>/dev/null | head -1)
  [ -n "$hit" ] || hit=$(tmo 20 mdfind "kMDItemContentType == 'com.apple.application-bundle'" 2>/dev/null | head -1)      # one app missing is no proof
  if [ -n "$hit" ] && [ "$crashes" -lt 3 ] && ! forced search; then ok search "Spotlight finds things"; return 0; fi
  [ -z "$hit" ] && found search "Spotlight can't find any app on this Mac, so its index is damaged"
  [ "$crashes" -ge 3 ] && found search "Spotlight's indexer crashed $crashes times this week"
  may_fix search "Rebuild the Spotlight index (your files are not touched; searches are slower for a while)?" || return 0
  need_run search || return 0
  record NOTE "Spotlight index rebuilt; nothing to undo (the index is rebuilt from your files)" || return 0
  q mdutil -E / >/dev/null; [ -d /System/Volumes/Data ] && q mdutil -E /System/Volumes/Data >/dev/null
  mark_done search
  if wait_for 6 spot_on; then fixed search "the Spotlight index is being rebuilt in the background, which can take a few hours. Your files were not touched"
  else warn search "Spotlight could not start rebuilding. Restart the Mac and run this again."; fi
}

# ---------------------------------------------------------------- Finder, Dock, icon and thumbnail caches

check_shell() {
  want shell || return 0
  [ -n "$CHOME" ] || { skipped shell "no one is logged in at the screen"; return 0; }
  local app c f bad="" restart=""
  for app in Finder Dock SystemUIServer; do
    c=$(recent_crashes "$app" shell)
    [ "$c" -ge 3 ] && { found shell "$app crashed $c times this week"; restart="$restart $app"; }
  done
  for f in com.apple.dock com.apple.finder com.apple.systemuiserver; do
    p="$CHOME/Library/Preferences/$f.plist"
    [ -f "$p" ] && ! plutil -lint "$p" >/dev/null 2>&1 && { found shell "the settings file of $(case $f in (*dock) echo "the Dock";; (*finder) echo Finder;; (*) echo "the menu bar";; esac) is damaged"; bad="$bad $p"; }
  done
  if [ -z "$bad$restart" ] && ! forced shell; then ok shell "Finder and Dock not crashing; their settings files are fine"; return 0; fi
  may_fix shell "Repair Finder and the Dock (damaged settings files are kept in Quarantine)?" || return 0
  need_run shell || return 0
  for p in $bad; do qmove "$p"; done
  [ -n "$bad" ] && as_user "$CUID" killall cfprefsd
  FORCE="$FORCE,iconcache"; mark_done shell
  for app in Dock Finder SystemUIServer; do as_user "$CUID" killall "$app" >/dev/null 2>&1; done
  sleep 1; wait_for 5 pgrep -x Dock
  local left=0
  for p in $bad; do [ -f "$p" ] && ! plutil -lint "$p" >/dev/null 2>&1 && left=1; done
  if [ $left = 0 ] && pgrep -x Dock >/dev/null 2>&1; then
    fixed shell "Finder and Dock restarted$( [ -n "$bad" ] && echo '. Their damaged settings were set aside, so the Dock looks new; undo brings the old one back')"
  else warn shell "Finder or the Dock still isn't right. Log out and back in; if it keeps crashing, restart the Mac holding the Shift key once."; fi
}

check_iconcache() {
  want iconcache || return 0
  forced iconcache || return 0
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
  pgrep -x Dock >/dev/null 2>&1 && fixed iconcache "icons and picture previews are being rebuilt. Restart the Mac if some still look wrong" \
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
  if [ -z "$list" ]; then ok startup "only Apple's own things start by themselves"; return 0; fi
  echo "start-up items, heaviest first (average processor use, memory): $(echo "$list" | head -5 | awk '{printf "%s%s %.1f%% %dMB", (NR>1?", ":""), $4, $1/10, $2}')" >>"$DLOG"
  while read -r pct rss dom label; do
    [ -n "$label" ] || continue
    echo "$label" | grep -qiE "$KEEP" && continue
    if [ "$pct" -ge "${APPS_HEAVY_PERMILLE:-50}" ] || [ "$rss" -ge "${APPS_HEAVY_MB:-1024}" ]; then heavy="$heavy $dom/$label"; fi
  done <<EOF
$list
EOF
  heavy=$(echo $heavy | tr ' ' '\n' | head -3 | tr '\n' ' ')
  if [ -z "$(echo $heavy)" ]; then ok startup "nothing that starts by itself is slowing this Mac down"; return 0; fi
  if ! forced startup; then   # someone installed these for a reason (a server, a sync or work program), so only point them out
    ok startup "these always run and use a lot of this Mac's power: $(echo $heavy | sed 's#[a-z]*/[0-9]*/##g; s#system/##g; s/ /, /g'). They were left on; to stop one, uninstall its app or look in System Settings > General > Login Items"
    return 0
  fi
  found startup "start-up item(s) using a lot of CPU or memory all the time: $(echo $heavy | sed 's#[a-z]*/[0-9]*/##g; s#system/##g')"
  may_fix startup "Stop them starting automatically (they stay installed; undo turns them back on)?" || return 0
  need_run startup || return 0
  for x in $heavy; do dom=${x%/*}; label=${x##*/}; record LAUNCHCTL_ENABLE "$dom" "$label"; q launchctl disable "$dom/$label" && n=$((n+1)); done
  local left=0
  for x in $heavy; do dom=${x%/*}; label=${x##*/}; launchctl print-disabled "$dom" 2>/dev/null | grep -F "\"$label\"" | grep -qE "=> (true|disabled)" || left=1; done
  [ $left = 0 ] && fixed startup "$(some $n "heavy start-up item") won't start by itself any more. It is still installed" \
               || warn startup "some start-up items could not be switched off. Look in System Settings > General > Login Items."
}

# ---------------------------------------------------------------- clock and time zone

check_clock() {
  want clock || return 0
  local ntp tz net skew="" by=""
  ntp=$(systemsetup -getusingnetworktime 2>/dev/null | awk -F': ' '{print $2}')
  tz=$(readlink /etc/localtime 2>/dev/null | sed 's#.*zoneinfo/##')
  [ "$ntp" = Off ] && by=". Setting it automatically is switched off and was left off"
  net=$(net_time) && skew=$(abs $(($(date -u +%s)-net)))
  if ! forced clock; then
    if [ -z "$skew" ]; then skipped clock "couldn't get the right time from the internet to compare with$by"; return 0; fi
    if [ "$skew" -lt 120 ]; then ok clock "the clock is right${tz:+, time zone $tz}$by"; return 0; fi
  fi
  [ "${skew:-0}" -ge 120 ] && found clock "the clock is wrong by $(how_long "$skew"); websites and updates can fail because of it"
  may_fix clock "Switch automatic time on and correct the clock?" || return 0
  need_run clock || return 0
  [ "$ntp" = Off ] && { record MAC_NTP_OFF && q systemsetup -setusingnetworktime on >/dev/null; }
  note "Setting the clock..."; tmo 25 sntp -sS time.apple.com >/dev/null 2>&1
  net=$(net_time)
  if [ -z "$net" ]; then
    warn clock "the clock couldn't be checked because this Mac is offline. Run this again once you're online."
  elif [ "$(abs $(($(date -u +%s)-net)))" -lt 120 ]; then
    fixed clock "the clock is right again${tz:+ (time zone $tz)}. If the hour is still off, pick your city in System Settings > General > Date & Time"
  else warn clock "the clock could not be corrected. Open System Settings > General > Date & Time and switch on automatic time."; fi
}

# ---------------------------------------------------------------- run

area browsers  "Browsers" check_browsers
area proxy     "Internet proxy" check_proxy
area printers  "Printers" check_printers "launchctl kickstart -k system/org.cups.cupsd" false
area audio     "Sound" check_audio
area bluetooth "Bluetooth" check_bluetooth
area wifi      "Wi-Fi" check_wifi
area search    "Spotlight search" check_search
area shell     "Finder and the Dock" check_shell
if [ $ICONS = yes ]; then area iconcache "Icons" check_iconcache; else check_iconcache; fi      # else only when the line above asked for it
area startup   "Things that start by themselves" check_startup
area clock     "Clock" check_clock
finish
