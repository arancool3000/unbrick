#!/usr/bin/env bash
# Unbrick apps fixer for Linux and Raspberry Pi: everyday app and feature repairs.
#
#   sudo bash apps-linux.sh [auto|scan|ask] [--only a,b] [--force a,b] [--no-report]
#   sudo bash apps-linux.sh undo [last|<run id>]
#   bash apps-linux.sh list                      runs that can be undone
#
# Areas: browsers proxy printers audio bluetooth wifi search shell iconcache startup clock
# Each area detects first, fixes only when the problem is there (or it is named in --force), then checks again.
# auto (default) fixes by itself, scan only looks, ask asks on the terminal before each fix.
# Every change is logged before it is made (Quarantine/apps/<run>/restore.log); "undo" reverses a whole run.

OS=linux
SELF_NAME=apps-linux.sh
HERE=$(cd "$(dirname "$0")" 2>/dev/null && pwd)
STICK=${UNBRICK_STICK:-$(cd "$HERE/../../.." 2>/dev/null && pwd)}
. "$HERE/apps-common.sh" || { echo "  WARNING: apps: a file is missing from the stick (apps-common.sh). Rebuild or re-copy the stick."; exit 3; }
export LC_ALL=C

MODE=auto; ONLY=""; FORCE=""; REPORT_ON=1; ACTION=run; UNDO_ID=last
while [ $# -gt 0 ]; do
  case "$1" in
    auto|scan|ask) MODE=$1 ;;
    undo) ACTION=undo; [ -n "$2" ] && { UNDO_ID=$2; shift; } ;;
    list) ACTION=list ;;
    --only) ONLY=$2; shift ;;
    --force) FORCE=$2; shift ;;
    --no-report) REPORT_ON=0 ;;
    *) echo "  SKIPPED apps: unknown option ignored."; ;;
  esac
  shift
done

mkdir -p "$STICK/Reports/details" 2>/dev/null && DLOG="$STICK/Reports/details/apps-linux-$STAMP.log"
{ : >>"$DLOG"; } 2>/dev/null || DLOG=/dev/null
REPORT=""; [ $REPORT_ON = 1 ] && REPORT="$STICK/Reports/apps-linux-$STAMP.txt" && { { : >>"$REPORT"; } 2>/dev/null || REPORT=""; }

if [ "$ACTION" = list ]; then
  ls -1 "$STICK/Quarantine/apps" 2>/dev/null | grep '^linux-' | while read -r r; do
    [ -f "$STICK/Quarantine/apps/$r/UNDONE" ] && s="already undone" || s="can be undone"
    echo "  $r  ($(grep -c . "$STICK/Quarantine/apps/$r/restore.log" 2>/dev/null) change(s), $s)"
  done; exit 0
fi

IS_ROOT=0; [ "$(id -u)" = 0 ] && IS_ROOT=1
if [ $IS_ROOT = 0 ] && [ "$MODE" != scan ]; then
  _ln "  SKIPPED apps: needs administrator rights to repair (run it with sudo). Checking only."
  MODE=scan
fi

# ---------------------------------------------------------------- desktop users

DESKTOP_UIDS=""
for s in $(loginctl list-sessions --no-legend 2>/dev/null | awk '{print $1}'); do
  t=$(loginctl show-session "$s" -p Type --value 2>/dev/null); u=$(loginctl show-session "$s" -p User --value 2>/dev/null)
  case "$t" in x11|wayland|mir) case " $DESKTOP_UIDS " in *" $u "*) ;; *) DESKTOP_UIDS="$DESKTOP_UIDS $u";; esac ;; esac
done
[ $IS_ROOT = 0 ] && DESKTOP_UIDS=$(id -u)
[ -n "${APPS_DESKTOP_UIDS:-}" ] && DESKTOP_UIDS=$(echo "$APPS_DESKTOP_UIDS" | tr -c '0-9\n' ' ')   # tests, or a session loginctl doesn't list

as_user() {  # as_user UID cmd...  (runs in that person's desktop session)
  local u=$1; shift
  local env="XDG_RUNTIME_DIR=/run/user/$u DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$u/bus"
  if [ "$(id -u)" = "$u" ]; then env $env "$@" 2>>"$DLOG"; return $?; fi
  if have runuser; then runuser -u "$(id -nu "$u")" -- env $env "$@" 2>>"$DLOG"
  elif have sudo; then sudo -u "#$u" env $env "$@" 2>>"$DLOG"
  else return 127; fi
}

undo_os() {  # TYPE a b c d run_dir
  undo_cups "$@"; local r=$?; [ $r -ne 3 ] && return $r
  case "$1" in
    SVC_ENABLE) q systemctl enable "$2" >/dev/null ;;
    NTP_OFF) q timedatectl set-ntp false ;;
    RFKILL_BLOCK) q rfkill block "$2" ;;
    NM_RADIO_OFF) q nmcli radio wifi off ;;
    NM_BSSID) q nmcli connection modify "$2" 802-11-wireless.bssid "$3" ;;
    GSET) as_user "$2" gsettings set "$3" "$4" "$5" ;;
    AUDIO_DEFAULT) as_user "$2" pactl set-default-sink "$3" ;;
    AUDIO_MUTE) as_user "$2" pactl set-sink-mute "$3" 1 ;;
    AUDIO_VOL) as_user "$2" pactl set-sink-volume "$3" "$4%" ;;
    *) return 1 ;;
  esac
}

if [ "$ACTION" = undo ]; then
  if [ $IS_ROOT = 0 ]; then _ln "  WARNING: undo: needs administrator rights (run it with sudo)."; exit 2; fi
  do_undo "$UNDO_ID"; rc=$?; clean_dlog; exit $rc
fi

ALL="browsers proxy printers audio bluetooth wifi search shell iconcache startup clock"
_ln "Unbrick everyday fixes ($( [ $MODE = scan ] && echo "check only, nothing is changed" || echo "fix mode"))"
check_area_names "$ALL"; plan "$ALL"

# ---------------------------------------------------------------- browsers

check_browsers() {
  want browsers || return 0
  if ! have python3; then skipped browsers "needs Python 3, which this system doesn't have"; return 0; fi
  check_browser_profiles
}

# ---------------------------------------------------------------- proxy

check_proxy() {
  want proxy || return 0
  local f line val hp h p dead="" alive="" away="" u mode gh gp NL='
'
  # file names can hold spaces: loop over the globs directly and keep lists one item per line
  for f in /etc/environment /etc/profile.d/*.sh /etc/apt/apt.conf.d/*; do
    [ -f "$f" ] || continue
    case "$f" in *"$NL"*|*"	"*) continue;; esac
    while IFS= read -r line; do      # only the lines that set a proxy: these files can be long
      case "$line" in \#*|//*) continue;; esac
      val=$(echo "$line" | grep -oiE '(https?|all|ftp)_proxy=["'\'']?[a-z]+://[^"'\'' ;]+|Acquire::https?::Proxy +"[^"]+"' | grep -oE '[a-z]+://[^"'\'' ;]+' | head -1)
      [ -n "$val" ] || continue
      hp=${val#*://}; hp=${hp#*@}; hp=${hp%%/*}; h=${hp%:*}; p=${hp##*:}; [ "$p" = "$hp" ] && p=80
      if answers "$h" "$p"; then alive="$alive $h:$p"; elif is_local "$h" || forced proxy; then dead="$dead$NL$f"; else away="$away $h:$p"; fi
    done <<EOF1
$(grep -iE '(https?|all|ftp)_proxy=|Acquire::https?::Proxy' "$f" 2>/dev/null | sed 's/^[[:space:]]*//')
EOF1
  done
  for u in $DESKTOP_UIDS; do
    have gsettings || break
    mode=$(as_user "$u" gsettings get org.gnome.system.proxy mode | tr -d "'")
    if [ "$mode" = manual ]; then
      gh=$(as_user "$u" gsettings get org.gnome.system.proxy.http host | tr -d "'"); gp=$(as_user "$u" gsettings get org.gnome.system.proxy.http port)
      [ -z "$gh" ] && { gh=$(as_user "$u" gsettings get org.gnome.system.proxy.https host | tr -d "'"); gp=$(as_user "$u" gsettings get org.gnome.system.proxy.https port); }
      if [ -n "$gh" ] && ! answers "$gh" "${gp:-80}"; then if is_local "$gh" || forced proxy; then dead="$dead${NL}gsettings:$u"; else away="$away $gh:$gp"; fi; elif [ -n "$gh" ]; then alive="$alive $gh:$gp"; fi
    elif [ "$mode" = auto ] && forced proxy; then dead="$dead${NL}gsettings:$u"
    fi
  done
  if forced proxy && [ -n "$alive" ]; then
    for f in /etc/environment /etc/profile.d/*.sh /etc/apt/apt.conf.d/*; do
      [ -f "$f" ] && grep -qiE '_proxy=|Acquire::https?::Proxy' "$f" 2>/dev/null && dead="$dead$NL$f"
    done
  fi
  [ -n "$away" ] && warn proxy "a proxy is set that can't be reached from here ($(echo $away | tr ' ' '\n' | sort -u | tr '\n' ' ' | sed 's/ $//')), so it was left alone. If it is from work or school, join their network or VPN; if it isn't yours, remove it in Settings > Network > Proxy."
  if [ -z "$(echo "$dead" | grep .)" ]; then
    [ -n "$away" ] && return 0
    if [ -n "$alive" ]; then ok proxy "a proxy is set ($(echo $alive | tr ' ' '\n' | sort -u | tr '\n' ' ' | sed 's/ $//')) and it answers. If you didn't set one, remove it in Settings > Network > Proxy."
    else ok proxy "no proxy set; connections go straight out"; fi
    return 0
  fi
  found proxy "a proxy that doesn't answer is set, so apps can't reach the internet"
  may_fix proxy "Switch the broken proxy off (the old setting is saved)?" || return 0
  need_run proxy || return 0
  local n=0
  while IFS= read -r f <&3; do
    [ -n "$f" ] || continue
    case "$f" in
      gsettings:*) u=${f#gsettings:}
                   record GSET "$u" org.gnome.system.proxy mode "$(as_user "$u" gsettings get org.gnome.system.proxy mode </dev/null)" || break
                   as_user "$u" gsettings set org.gnome.system.proxy mode none </dev/null && n=$((n+1)) ;;
      *) qedit_backup "$f" || continue
         sed -i -E '/^[[:space:]]*#/!{/(https?|all|ftp|HTTPS?|ALL|FTP)_(proxy|PROXY)=|Acquire::https?::Proxy/s/^/# switched off by Unbrick: /}' "$f" 2>>"$DLOG" || continue
         # a line inside an "if ... fi" can't just be taken out: put the file back if it no longer makes sense
         case "$f" in *.sh) if ! bash -n "$f" 2>/dev/null; then cat "$RUN_DIR/$QREL" >"$f"; warn proxy "a script sets the broken proxy ($f). Remove it there by hand."; continue; fi ;; esac
         n=$((n+1)) ;;
    esac
  done 3<<EOF3
$(echo "$dead" | grep . | sort -u)
EOF3
  if [ $n = 0 ]; then warn proxy "the broken proxy setting could not be switched off, so nothing was changed. Remove it in Settings > Network > Proxy."; return 0; fi
  fixed proxy "$(some $n "broken proxy setting") switched off. Close and reopen your programs to use it"
}

# ---------------------------------------------------------------- audio (PipeWire / PulseAudio)

real_sink() { as_user "$1" pactl list short sinks | awk '{print $2}' | grep -v '^auto_null$' | grep -q .; }
check_audio() {
  want audio || return 0
  if [ -z "$DESKTOP_UIDS" ]; then skipped audio "no one is logged in to a desktop, so there is no sound session to check"; return 0; fi
  if ! have pactl; then skipped audio "the sound tools (pactl) aren't installed"; return 0; fi
  local u info sinks def real mute vol problem quiet
  for u in $DESKTOP_UIDS; do
    problem=""; quiet=""
    info=$(as_user "$u" pactl info)
    if [ -z "$info" ]; then problem="the sound service isn't running"
    else
      sinks=$(as_user "$u" pactl list short sinks | awk '{print $2}')
      real=$(echo "$sinks" | grep -v '^auto_null$' | grep -v '^$' | head -1)
      def=$(echo "$info" | awk -F': ' '/^Default Sink:/{print $2}')
      if [ -z "$real" ]; then
        if grep -q "no soundcards" /proc/asound/cards 2>/dev/null || [ ! -e /proc/asound/cards ]; then
          warn audio "no sound hardware was found, so its driver may be missing. Plug in headphones or a USB/HDMI audio device to test."
          continue
        fi
        problem="no speakers or headphones show up although the sound hardware is there"
      elif [ -z "$def" ] || [ "$def" = auto_null ] || ! echo "$sinks" | grep -qx "$def"; then
        problem="no output is chosen for sound"
      else
        mute=$(as_user "$u" pactl list sinks | awk -v s="$def" '$1=="Name:"{n=$2} n==s && /Mute:/{print $2; exit}')
        vol=$(as_user "$u" pactl list sinks | awk -v s="$def" '$1=="Name:"{n=$2} n==s && /^[[:space:]]*Volume:/{for(i=1;i<=NF;i++) if($i ~ /%$/){gsub("%","",$i); print $i; exit}}')
        [ "$mute" = yes ] && quiet="muted"
        [ -n "$vol" ] && [ "$vol" -eq 0 ] 2>/dev/null && quiet="turned down to zero"
      fi
    fi
    if [ -n "$quiet" ]; then      # most people mute on purpose, so nobody is surprised by sound: only on request
      if [ "$MODE" = ask ] || forced audio; then problem="sound is $quiet"
      else ok audio "sound works, but it is $quiet. It was left like that; use the volume keys to turn it up"; continue; fi
    fi
    if [ -z "$problem" ] && ! forced audio; then ok audio "sound works and an output is chosen"; continue; fi
    [ -n "$problem" ] && found audio "$problem"
    may_fix audio "Repair sound (restart the sound service, choose an output, unmute)?" || continue
    need_run audio || return 0
    case "$problem" in
      "sound is muted") record AUDIO_MUTE "$u" "$def" && as_user "$u" pactl set-sink-mute "$def" 0 ;;
      "sound is turned down to zero") record AUDIO_VOL "$u" "$def" 0 && as_user "$u" pactl set-sink-volume "$def" 50% ;;
      *)
        if [ -z "$real" ] && [ -d "$(home_of_uid "$u")/.local/state/wireplumber" ]; then
          qmove "$(home_of_uid "$u")/.local/state/wireplumber"      # remembered device state, a common cause
        fi
        as_user "$u" systemctl --user restart pipewire pipewire-pulse wireplumber >/dev/null || as_user "$u" pulseaudio -k
        wait_for 6 real_sink "$u"
        real=$(as_user "$u" pactl list short sinks | awk '{print $2}' | grep -v '^auto_null$' | head -1)
        def=$(as_user "$u" pactl info | awk -F': ' '/^Default Sink:/{print $2}')
        if [ -n "$real" ] && { [ -z "$def" ] || [ "$def" = auto_null ]; }; then
          record AUDIO_DEFAULT "$u" "${def:-auto_null}" && as_user "$u" pactl set-default-sink "$real"
        fi ;;
    esac
    def=$(as_user "$u" pactl info | awk -F': ' '/^Default Sink:/{print $2}')
    mute=$(as_user "$u" pactl list sinks | awk -v s="$def" '$1=="Name:"{n=$2} n==s && /Mute:/{print $2; exit}')
    if [ -n "$def" ] && [ "$def" != auto_null ] && [ "$mute" = yes ]; then fixed audio "sound works again. It is still muted; use the volume keys to turn it up"
    elif [ -n "$def" ] && [ "$def" != auto_null ]; then fixed audio "sound works again"
    elif as_user "$u" pactl info >/dev/null 2>&1 && { grep -q "no soundcards" /proc/asound/cards 2>/dev/null || [ ! -e /proc/asound/cards ]; }; then
      warn audio "the sound service runs again, but no sound hardware was found. Plug in headphones or a USB/HDMI audio device to test."
    else warn audio "sound is still missing. Check the speaker cable or Bluetooth headphones, then restart the computer."; fi
  done
}

# ---------------------------------------------------------------- bluetooth

bt_seen() { tmo 8 bluetoothctl show 2>/dev/null | grep -q Controller; }
check_bluetooth() {
  want bluetooth || return 0
  if ! ls /sys/class/bluetooth/hci* >/dev/null 2>&1; then skipped bluetooth "this computer has no Bluetooth adapter switched on"; return 0; fi
  if ! systemctl list-unit-files bluetooth.service >/dev/null 2>&1 || ! systemctl cat bluetooth.service >/dev/null 2>&1; then
    skipped bluetooth "the Bluetooth service (BlueZ) isn't installed"; return 0
  fi
  local hard soft act problem=""
  hard=$(rfkill list bluetooth 2>/dev/null | grep -c "Hard blocked: yes"); soft=$(rfkill list bluetooth 2>/dev/null | grep -c "Soft blocked: yes")
  if [ "$hard" -gt 0 ]; then warn bluetooth "Bluetooth is switched off by a hardware switch or key (often a key with an aeroplane or Bluetooth symbol)."; return 0; fi
  act=$(systemctl is-active bluetooth 2>/dev/null)
  if [ "$act" = failed ]; then problem="the Bluetooth service crashed"
  elif [ "$act" != active ] && [ "$(systemctl is-enabled bluetooth 2>/dev/null)" = enabled ]; then problem="the Bluetooth service is not running"
  elif [ "$act" = active ] && have bluetoothctl && ! tmo 8 bluetoothctl show 2>/dev/null | grep -q "Controller"; then problem="the Bluetooth service can't see the adapter"
  fi
  if [ -z "$problem" ] && ! forced bluetooth; then
    [ "$soft" -gt 0 ] && ok bluetooth "Bluetooth is turned off in settings (turn it on in Settings if you need it)" || ok bluetooth "Bluetooth service running and sees the adapter"
    return 0
  fi
  [ -n "$problem" ] && found bluetooth "$problem"
  may_fix bluetooth "Restart Bluetooth (paired devices are kept)?" || return 0
  q systemctl restart bluetooth; wait_for 3 bt_seen
  if have bluetoothctl && ! tmo 8 bluetoothctl show 2>/dev/null | grep -q "Controller"; then
    lsmod 2>/dev/null | grep -q '^btusb' && { q modprobe -r btusb; sleep 1; q modprobe btusb; sleep 3; q systemctl restart bluetooth; wait_for 3 bt_seen; }
  fi
  if [ "$(systemctl is-active bluetooth 2>/dev/null)" = active ] && { ! have bluetoothctl || tmo 8 bluetoothctl show 2>/dev/null | grep -q Controller; }; then
    fixed bluetooth "Bluetooth restarted and sees the adapter again; paired devices kept"
  else warn bluetooth "Bluetooth still isn't working. Restart the computer; if it stays broken the adapter may need a driver update."; fi
}

# ---------------------------------------------------------------- Wi-Fi (NetworkManager)

wifi_dev() { nmcli -t -f DEVICE,TYPE,STATE device 2>/dev/null | awk -F: '$2=="wifi"{print $1":"$3; exit}'; }

wifi_up() { case "$(wifi_dev)" in *:connected) return 0;; esac; return 1; }
check_wifi() {
  want wifi || return 0
  if ! have nmcli; then
    if ls /sys/class/net/*/wireless >/dev/null 2>&1; then skipped wifi "this system manages Wi-Fi without NetworkManager; not checked"; else skipped wifi "no Wi-Fi on this computer"; fi
    return 0
  fi
  if ! systemctl is-active NetworkManager >/dev/null 2>&1; then
    found wifi "the network service (NetworkManager) is not running"
    may_fix wifi "Restart the network service?" || return 0
    q systemctl restart NetworkManager; wait_for 5 systemctl is-active NetworkManager
    systemctl is-active NetworkManager >/dev/null 2>&1 && fixed wifi "network service restarted" || { warn wifi "the network service won't start. Restart the computer."; return 0; }
  fi
  local d dev st radio saved vis name conn
  if tr -d ' \n' 2>/dev/null <"${UNBRICK_STATE_DIR:-/var/lib/unbrick}/behaviour.json" | grep -q '"lockdown":{' && [ "$(nmcli networking connectivity check 2>/dev/null)" != full ]; then
    warn wifi "Unbrick switched the network off because a program was attacking this computer, so it was left off. Run Repair first. After that, switch it back on: sudo python3 ScanAndFix/behaviour.py network-on"; return 0
  fi
  if [ "$(nmcli networking 2>/dev/null)" = disabled ]; then warn wifi "all networking is switched off on this computer. Switch it on from the network icon, or type in a terminal: nmcli networking on"; return 0; fi
  d=$(wifi_dev); dev=${d%%:*}; st=${d#*:}
  if [ -z "$d" ]; then
    if rfkill list wifi 2>/dev/null | grep -q "Hard blocked: yes"; then warn wifi "Wi-Fi is switched off by a hardware switch or key."; else skipped wifi "no Wi-Fi adapter found"; fi
    return 0
  fi
  radio=$(nmcli radio wifi 2>/dev/null)
  conn=$(nmcli networking connectivity check 2>/dev/null)
  if [ "$radio" = disabled ] || [ "$st" = unavailable ]; then
    if [ "$conn" = full ] && ! forced wifi; then ok wifi "Wi-Fi is off, but this computer is online another way"; return 0; fi
    if rfkill list wifi 2>/dev/null | grep -q "Hard blocked: yes"; then warn wifi "Wi-Fi is switched off by a hardware switch or key."; return 0; fi
    found wifi "Wi-Fi is switched off and this computer is offline"
    may_fix wifi "Turn Wi-Fi on?" || return 0
    need_run wifi || return 0
    if rfkill list wifi 2>/dev/null | grep -q "Soft blocked: yes"; then record RFKILL_BLOCK wifi && q rfkill unblock wifi; fi
    [ "$radio" = disabled ] && { record NM_RADIO_OFF && q nmcli radio wifi on; }
    note "Waiting for Wi-Fi to connect..."; wait_for 12 wifi_up; d=$(wifi_dev); st=${d#*:}
    case "$st" in connected) fixed wifi "Wi-Fi turned on and connected"; return 0;; unavailable) warn wifi "Wi-Fi still won't turn on. Restart the computer."; return 0;; esac
  fi
  if [ "$st" = connected ] && [ "$conn" != limited ] && [ "$conn" != none ] && ! forced wifi; then
    [ "$conn" = portal ] && { warn wifi "connected, but the network wants you to sign in: open a web browser and follow its page."; return 0; }
    ok wifi "Wi-Fi connected$( [ "$conn" = full ] && echo ' and online')"; return 0
  fi
  if [ "$conn" = full ] && ! forced wifi; then ok wifi "Wi-Fi isn't connected, but this computer is online another way"; return 0; fi
  # disconnected (or connected without internet): rejoin a saved network that is in range, never forgetting it
  saved=$(nmcli -t -f NAME,TYPE connection show 2>/dev/null | awk -F: '$2=="802-11-wireless"{print $1}')
  if [ -z "$saved" ]; then ok wifi "Wi-Fi is on but no network is saved yet; pick one in the network menu"; return 0; fi
  vis=$(tmo 20 nmcli -t -f SSID device wifi list --rescan yes 2>/dev/null | sort -u)
  name=""
  while IFS= read -r c; do
    [ -n "$c" ] || continue
    s=$(nmcli -g 802-11-wireless.ssid connection show "$c" 2>/dev/null)
    echo "$vis" | grep -qxF "$s" && { name=$c; break; }
  done <<EOF
$saved
EOF
  if [ -z "$name" ]; then ok wifi "Wi-Fi is on; none of your saved networks is in range right now"; return 0; fi
  found wifi "a saved Wi-Fi network is in range but not connected$( [ "$conn" = limited ] && echo ' (or connected without internet)')"
  may_fix wifi "Reconnect to the saved network (it stays saved)?" || return 0
  need_run wifi || return 0
  note "Reconnecting. This can take a minute..."
  q nmcli connection down "$name" >/dev/null
  if ! tmo 40 nmcli connection up "$name" >/dev/null 2>&1; then
    local b; b=$(nmcli -g 802-11-wireless.bssid connection show "$name" 2>/dev/null)
    if [ -n "$b" ]; then record NM_BSSID "$name" "$b" && q nmcli connection modify "$name" 802-11-wireless.bssid ""; fi
    tmo 40 nmcli connection up "$name" >/dev/null 2>&1
  fi
  wait_for 3 wifi_up; d=$(wifi_dev); st=${d#*:}; conn=$(nmcli networking connectivity check 2>/dev/null)
  if [ "$st" = connected ] && [ "$conn" != none ]; then fixed wifi "reconnected to your saved Wi-Fi network (all saved networks kept)"
  else warn wifi "couldn't reconnect. Check the Wi-Fi password in Settings and restart the router."; fi
}

# ---------------------------------------------------------------- desktop search index

crash_list() { have coredumpctl && tmo 20 coredumpctl list --no-legend --since="@$(( $(date +%s) - $(look_back "$1")*60 ))" 2>/dev/null; }      # AREA: crashes this week, or since its last repair

check_search() {
  want search || return 0
  local u h c used=0
  for u in $DESKTOP_UIDS; do
    h=$(home_of_uid "$u") || continue
    if have tracker3 || have localsearch; then
      used=1
      c=$(crash_list search | grep -cE 'tracker-miner|tracker-extract|localsearch')
      if [ "$c" -ge 2 ] || forced search; then
        [ "$c" -ge 2 ] && found search "the file-search indexer crashed $c times this week"
        may_fix search "Rebuild the search index?" || continue
        need_run search || return 0
        as_user "$u" tracker3 daemon -k >/dev/null 2>&1 || as_user "$u" localsearch daemon -k >/dev/null 2>&1
        for d in "$h/.cache/tracker3" "$h/.cache/localsearch" "$h/.cache/tracker"; do [ -d "$d" ] && qrename "$d"; done
        as_user "$u" systemctl --user restart tracker-miner-fs-3.service localsearch-3.service >/dev/null 2>&1
        mark_done search
        fixed search "the search index is being rebuilt. Searching is slower for a while"
      else ok search "desktop search index healthy"; fi
    elif have balooctl6 || have balooctl; then
      used=1; local b; b=$(command -v balooctl6 || command -v balooctl)
      if as_user "$u" "$b" status 2>&1 | grep -qiE "could not be opened|corrupt|not running" && [ "$(as_user "$u" "$b" status 2>&1 | grep -ci disabled)" = 0 ] || forced search; then
        found search "the file-search index is damaged"
        may_fix search "Rebuild the search index?" || continue
        need_run search || return 0
        as_user "$u" "$b" disable >/dev/null; [ -d "$h/.local/share/baloo" ] && qrename "$h/.local/share/baloo"; as_user "$u" "$b" enable >/dev/null
        fixed search "the search index is being rebuilt. Searching is slower for a while"
      else ok search "desktop search index healthy"; fi
    fi
  done
  [ $used = 0 ] && skipped search "no desktop search index on this computer"
}

# ---------------------------------------------------------------- desktop shell, thumbnails, icon caches

check_shell() {
  want shell || return 0
  local c comp u list bad=0
  list=$(crash_list shell)
  for comp in gnome-shell plasmashell nautilus dolphin xfce4-panel xfdesktop cinnamon lxpanel pcmanfm wf-panel-pi; do
    c=$(echo "$list" | grep -cE "(/|[[:space:]])$comp([[:space:]]|\$)")
    [ "$c" -ge 3 ] || continue
    bad=1; found shell "$comp (part of the desktop) crashed $c times this week"
    may_fix shell "Restart it and rebuild the thumbnail and icon caches?" || continue
    for u in $DESKTOP_UIDS; do
      case "$comp" in
        nautilus) as_user "$u" nautilus -q ;;
        xfce4-panel) as_user "$u" xfce4-panel -r ;;
        lxpanel) as_user "$u" lxpanelctl restart ;;
        pcmanfm|dolphin|xfdesktop) pkill -u "$u" -x "$comp" 2>/dev/null ;;
      esac
    done
    FORCE="$FORCE,iconcache"; mark_done shell
    case "$comp" in gnome-shell|plasmashell|cinnamon|wf-panel-pi) warn shell "$comp keeps crashing. Log out and back in; if it goes on, switch off the extension or theme you added last." ;;
      *) fixed shell "$comp restarted" ;; esac
  done
  [ $bad = 1 ] || ok shell "the desktop and file manager are not crashing"
}

check_iconcache() {
  want iconcache || return 0
  local bad="" t u h n big
  if have gtk-update-icon-cache; then
    for t in /usr/share/icons/*/; do
      t=${t%/}; [ -f "$t/index.theme" ] || continue
      if [ -f "$t/icon-theme.cache" ] && ! gtk-update-icon-cache --validate "$t" >/dev/null 2>&1; then bad="$bad $t"
      elif [ -f "$t/icon-theme.cache" ] && [ -n "$(find "$t" -mindepth 1 -maxdepth 1 -type d -newer "$t/icon-theme.cache" 2>/dev/null | head -1)" ]; then bad="$bad $t"
      fi
    done
  fi
  big=""
  for u in $DESKTOP_UIDS; do
    h=$(home_of_uid "$u") || continue
    n=$(ls -1 "$h/.cache/thumbnails/fail"/*/ 2>/dev/null | grep -c .)
    if [ "$n" -gt 500 ] || { forced iconcache && [ -d "$h/.cache/thumbnails" ]; }; then big="$big $h/.cache/thumbnails"; fi
  done
  if [ -z "$bad" ] && [ -z "$big" ]; then ok iconcache "icons and picture previews are fine"; return 0; fi
  [ -n "$bad" ] && found iconcache "$(some "$(echo $bad | wc -w | tr -d ' ')" "icon list") damaged or out of date, which gives blank or wrong icons"
  [ -n "$big" ] && found iconcache "the store of small picture previews needs rebuilding"
  may_fix iconcache "Rebuild the icon and thumbnail caches?" || return 0
  need_run iconcache || return 0
  local okc=0
  for t in $bad; do
    qedit_backup "$t/icon-theme.cache" || continue
    gtk-update-icon-cache -f -q "$t" >/dev/null 2>>"$DLOG" && gtk-update-icon-cache --validate "$t" >/dev/null 2>&1 && okc=$((okc+1))
  done
  for t in $big; do qrename "$t"; done
  if [ "$okc" = "$(echo $bad | wc -w | tr -d ' ')" ]; then fixed iconcache "$( [ -n "$bad" ] && echo "icons rebuilt" )$( [ -n "$bad" ] && [ -n "$big" ] && echo "; " )$( [ -n "$big" ] && echo "picture previews will be made again as you open folders" )"
  else warn iconcache "some icons could not be rebuilt. Reinstall the icon theme from the software centre."; fi
}

# ---------------------------------------------------------------- slow start-up

check_startup() {
  want startup || return 0
  if ! have systemd-analyze; then skipped startup "not a systemd system; start-up time not measured"; return 0; fi
  local total blame slow=${APPS_SLOW_BOOT:-60} netmounts u secs cand="" line
  total=$(systemd-analyze 2>/dev/null | head -1)
  case "$total" in *"="*) ;; *) skipped startup "start-up hasn't finished yet, so it can't be measured; try again in a minute"; return 0;; esac
  secs=$(echo "$total" | awk -F'= ' '{print $NF}' | awk '{t=0; for(i=1;i<=NF;i++){v=$i; if(v~/min$/){sub("min","",v);t+=v*60}else if(v~/ms$/){sub("ms","",v);t+=v/1000}else if(v~/s$/){sub("s","",v);t+=v}} printf "%d", t}')
  blame=$(systemd-analyze blame --no-pager 2>/dev/null | head -8)
  if [ "${secs:-0}" -lt "$slow" ] && ! forced startup; then ok startup "start-up time is normal (${secs}s)"; return 0; fi
  note "Start-up took about ${secs}s. Slowest parts: $(echo "$blame" | head -5 | awk '{printf "%s%s %s", (NR>1?", ":""), $NF, $1 ($2 ~ /s$/ ? " " $2 : "")}')"
  # on a server, other services may count on the network being ready first
  if [ -z "$DESKTOP_UIDS" ] && ! forced startup; then ok startup "start-up is slow, but no one uses a desktop here, so this may be a server and nothing was switched off"; return 0; fi
  netmounts=$(grep -vE '^[[:space:]]*#' /etc/fstab 2>/dev/null | grep -ciE 'nfs|cifs|smb|_netdev|sshfs')
  for u in NetworkManager-wait-online.service systemd-networkd-wait-online.service ModemManager.service; do
    line=$(echo "$blame" | awk -v u="$u" '$NF==u'); [ -n "$line" ] || line=$(systemd-analyze blame --no-pager 2>/dev/null | awk -v u="$u" '$NF==u')
    [ -n "$line" ] || continue
    secs_u=$(echo "$line" | awk '{t=0; for(i=1;i<NF;i++){v=$i; if(v~/min$/){sub("min","",v);t+=v*60}else if(v~/ms$/){sub("ms","",v);t+=v/1000}else if(v~/s$/){sub("s","",v);t+=v}} printf "%d", t}')
    [ "$(systemctl is-enabled "$u" 2>/dev/null)" = enabled ] || continue
    case "$u" in
      *wait-online*) [ "$netmounts" -gt 0 ] && continue; [ "$secs_u" -ge "${APPS_SLOW_UNIT:-10}" ] && cand="$cand $u" ;;
      ModemManager.service) [ "$secs_u" -ge "${APPS_SLOW_UNIT:-10}" ] && have mmcli && mmcli -L 2>/dev/null | grep -qi "no modems" && cand="$cand $u" ;;
    esac
  done
  if [ -z "$cand" ]; then ok startup "start-up is slow, but nothing in it is safe to switch off automatically"; return 0; fi
  found startup "start-up is slow (${secs}s) because it waits for something it doesn't need to:$cand"
  may_fix startup "Stop waiting for these at start-up (the services still run, they just don't hold up start-up)?" || return 0
  need_run startup || return 0
  for u in $cand; do record SVC_ENABLE "$u" && q systemctl disable "$u" >/dev/null; done
  local left=0; for u in $cand; do [ "$(systemctl is-enabled "$u" 2>/dev/null)" = enabled ] && left=1; done
  [ $left = 0 ] && fixed startup "start-up no longer waits for:$cand. The network still works as before. You'll notice it the next time you start" \
               || warn startup "some slow start-up items could not be switched off. Restart the computer and run this again."
}

# ---------------------------------------------------------------- clock and time zone

check_clock() {
  want clock || return 0
  have timedatectl || { skipped clock "this system has no clock service Unbrick knows"; return 0; }
  local ntp tz net skew="" by
  ntp=$(timedatectl show -p NTP --value 2>/dev/null); tz=$(timedatectl show -p Timezone --value 2>/dev/null)
  [ "$ntp" = no ] && by=". Setting it automatically is switched off and was left off"
  net=$(net_time) && skew=$(abs $(($(date -u +%s)-net)))
  if ! forced clock; then
    if [ -z "$skew" ]; then skipped clock "couldn't get the right time from the internet to compare with$by"; return 0; fi
    if [ "$skew" -lt 120 ]; then ok clock "the clock is right${tz:+, time zone $tz}$by"; return 0; fi
  fi
  [ "${skew:-0}" -ge 120 ] && found clock "the clock is wrong by $(how_long "$skew"); websites and updates can fail because of it"
  may_fix clock "Switch automatic time on and correct the clock?" || return 0
  need_run clock || return 0
  if [ "$ntp" = no ]; then record NTP_OFF && q timedatectl set-ntp true; fi
  [ "${skew:-0}" -ge 120 ] && { note "Setting the clock. This can take half a minute..."; wait_for 20 clock_right; }
  net=$(net_time)
  if [ -n "$net" ] && [ "$(abs $(($(date -u +%s)-net)))" -ge 120 ]; then
    record NOTE "clock set from internet time" && { q date -u -s "@$net" >/dev/null; q hwclock --systohc; }
  fi
  if [ -z "$net" ]; then
    warn clock "the clock couldn't be checked because this computer is offline. Run this again once you're online."
  elif [ "$(abs $(($(date -u +%s)-net)))" -lt 120 ]; then
    fixed clock "the clock is right again${tz:+ (time zone $tz)}. If the hour is still off, choose your zone in Settings > Date & Time"
  else warn clock "the clock could not be corrected. If it goes wrong after every power-off, the small battery on the main board is probably flat."; fi
}
clock_right() { [ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null)" = yes ]; }

# ---------------------------------------------------------------- run

print_off() { ! systemctl is-enabled cups.service >/dev/null 2>&1 && ! systemctl is-enabled cups.socket >/dev/null 2>&1; }

area browsers  "Browsers" check_browsers
area proxy     "Internet proxy" check_proxy
area printers  "Printers" check_printers "systemctl restart cups" print_off
area audio     "Sound" check_audio
area bluetooth "Bluetooth" check_bluetooth
area wifi      "Wi-Fi" check_wifi
area search    "File search" check_search
area shell     "Desktop" check_shell
area iconcache "Icons" check_iconcache
area startup   "Start-up time" check_startup
area clock     "Clock" check_clock
finish
