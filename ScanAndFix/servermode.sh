#!/bin/bash
# Server mode: Unbrick for Linux servers and Raspberry Pis that run on their own.
#   sudo bash servermode.sh on | off | status | confirm | allow-network | block <program>
#
# On:
#   1. ActiveRepair (SD card care, activerepair.sh)
#   2. Unbrick Live as a service, run from a copy in /opt/unbrick (restarts itself if it stops)
#   3. Prepare every night at 03:30: onto the stick when it is plugged in, else into /opt/unbrick/Prepared
#   4. Automatic security updates (Debian, Ubuntu, Raspberry Pi OS)
#   5. SSH: key-only login (only if an account has an SSH key) and no root login, with a backup
#   6. Firewall (ufw, else nftables): replies, SSH and everything already listening stay open; the rest is closed
#   7. Network watch: unknown programs connecting out raise an alert; when the tripwire fires (a reference
#      file is changed or locked) they are cut off the network with nftables until "allow-network"
# The SSH and firewall changes undo themselves after 2 minutes (and at the next start-up) unless you run
# "servermode.sh confirm", so a mistake can't lock you out. Off puts everything back from the backups.
# MODE=auto: no questions. MODE=scan: show what would change and change nothing.
# UNBRICK_FIREWALL=nft: use nftables even when ufw is installed.
set -u
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
SELF=$(readlink -f "$0" 2>/dev/null || echo "$0")
HERE=$(cd "$(dirname "$SELF")" 2>/dev/null && pwd); SRC=$(dirname "$HERE")
OPT=/opt/unbrick; ST=/var/lib/unbrick-server; BK=$ST/backup; LOG=$ST/servermode.log
UNITS=/etc/systemd/system; MARK="# Unbrick server mode"
GUARD_SECS=120
SSHD_MAIN=/etc/ssh/sshd_config; SSHD_DROPIN=/etc/ssh/sshd_config.d/00-unbrick-server.conf
APT_CONF=/etc/apt/apt.conf.d/52unbrick-auto-upgrades
FW_TABLE=unbrick_fw; NFT_FILE=$OPT/firewall.nft
LINK=/usr/local/sbin/unbrick-servermode
FILES="servermode.sh netguard.py live.py memcatch.py unlock.py quarantine.sh canary.py prepare.sh protect-heal.sh activerepair.sh"
ACT=${1:-status}; ARG=${2:-}

usage() {
  echo "Server mode for Linux servers and Raspberry Pis:"
  echo "  on             turn it on (SSH and firewall changes need 'confirm' within 2 minutes)"
  echo "  confirm        keep the SSH and firewall changes"
  echo "  status         what is on"
  echo "  allow-network  give programs cut off by the tripwire their network back"
  echo "  block <program>  cut one program off the network"
  echo "  off            undo everything"
}

case $ACT in
  on|off|status|confirm|allow-network|block|rollback|nightly) ;;
  -h|--help|help) usage; exit 0;;
  *) echo "Unknown choice. Use one of: on, off, status, confirm, allow-network, block <program>"; exit 1;;
esac
if [ "$(uname -s 2>/dev/null)" != Linux ]; then
  echo "Server mode is for Linux servers and Raspberry Pis. On this computer use Scan and Fix instead."; exit 1; fi
if [ ! -d /run/systemd/system ]; then
  echo "Server mode needs systemd, which this system doesn't use. Nothing was changed."; exit 1; fi
if [ "$(id -u)" != 0 ]; then
  if ! command -v sudo >/dev/null 2>&1; then echo "Server mode needs administrator rights: run it as root."; exit 1; fi
  if ! sudo -v 2>/dev/null; then
    echo "Server mode needs administrator rights and sudo didn't give them. Ask the administrator, then run: sudo bash servermode.sh $ACT"; exit 1; fi
  exec sudo MODE="${MODE:-ask}" UNBRICK_SSH="${SSH_CONNECTION:-}" UNBRICK_FIREWALL="${UNBRICK_FIREWALL:-}" bash "$SELF" "$@"
fi
if ! mkdir -p "$ST" 2>/dev/null || ! touch "$LOG" 2>/dev/null; then
  echo "Could not write to $ST (the disk may be full or read-only). Free some space or fix the disk, then try again."; exit 1; fi
chmod 700 "$ST"; chmod 600 "$LOG"
exec 2>>"$LOG"     # nothing raw ever reaches the person; details go to the log

# ---------- helpers ----------
HOSTN=$(hostname 2>/dev/null || echo none)
scrub() { sed -E -e 's#/(home|media|run/media)/[^/ ]+#/\1/~#g' -e 's/([0-9]{1,3}\.){3}[0-9]{1,3}/<ip>/g' -e "s/$HOSTN/<host>/g"; }
note() { printf '%s %s\n' "$(date '+%F %T')" "$*" | scrub >>"$LOG"; }
say()  { echo "$*"; note "$*"; }
q()    { "$@" 2>&1 | scrub >>"$LOG"; return "${PIPESTATUS[0]}"; }     # run quietly, keep the details in the log
getst() { sed -n "s/^$1=//p" "$ST/state" 2>/dev/null | tail -1; }
setst() { { grep -v "^$1=" "$ST/state" 2>/dev/null; echo "$1=$2"; } > "$ST/state.new"; mv -f "$ST/state.new" "$ST/state"; }
delst() { { grep -v "^$1=" "$ST/state" 2>/dev/null; } > "$ST/state.new"; mv -f "$ST/state.new" "$ST/state"; }
WARN=0
warn() { say "  WARNING: $*"; WARN=$((WARN + 1)); }
ask() {   # MODE=auto: yes. MODE=scan: no. Otherwise ask on the terminal.
  case "${MODE:-ask}" in
    auto) say "  $1 -> yes (automatic)"; return 0;;
    scan) return 1;;
  esac
  local a=""
  # (started from the app there is no keyboard to answer with: reading from it would wait for ever)
  case "$(ps -o stat= -p $$ 2>/dev/null || echo +)" in *+*)
    if { printf '  %s [y/N] ' "$1" >/dev/tty; } 2>/dev/null && read -r a </dev/tty 2>/dev/null; then
      case $a in y|Y|yes|Yes|YES) return 0;; esac; return 1; fi;; esac
  say "  This needs your yes, because it changes who can connect to this computer. Open a terminal and type:"
  say "    sudo bash \"$SELF\" on"
  return 1
}
backup_file() {   # keep the ORIGINAL copy of a file we change (the first one only)
  local f=$1 b="$BK/files$1"
  [ -e "$b" ] || [ -e "$b.absent" ] && return 0
  mkdir -p "$(dirname "$b")"
  if [ -e "$f" ]; then cp -a "$f" "$b"; else touch "$b.absent"; fi
}
put() { cp -a "$1" "$2.new.$$" && mv -f "$2.new.$$" "$2"; }   # atomic copy (never rewrite a running script in place)
unit_write() {   # unit_write <name>  (content on stdin); a unit that isn't ours is backed up first
  local u=$UNITS/$1
  if [ -f "$u" ] && ! grep -q "^$MARK" "$u" && [ ! -f "$BK/units/$1" ]; then
    mkdir -p "$BK/units"; cp -a "$u" "$BK/units/$1"
    echo "$(systemctl is-enabled "$1" 2>/dev/null) $(systemctl is-active "$1" 2>/dev/null)" > "$BK/units/$1.was"
  fi
  { echo "$MARK (servermode.sh). Removed by: servermode.sh off"; cat; } > "$u.new.$$" && mv -f "$u.new.$$" "$u"
}
unit_remove() {
  local n back=""
  for n in "$@"; do
    q systemctl disable --now "$n"
    if [ -f "$UNITS/$n" ] && grep -q "^$MARK" "$UNITS/$n"; then rm -f "$UNITS/$n"; fi
    [ -f "$BK/units/$n" ] && cp -a "$BK/units/$n" "$UNITS/$n" && back="$back $n"
  done
  q systemctl daemon-reload
  for n in $back; do   # a unit that was there before us goes back to how it was
    case $(cat "$BK/units/$n.was" 2>/dev/null) in enabled*) q systemctl enable "$n";; esac
    case $(cat "$BK/units/$n.was" 2>/dev/null) in *" active") q systemctl start "$n";; esac
  done
}
me_cmd() { if [ -e "$LINK" ]; then echo "sudo $(basename "$LINK")"; else echo "sudo bash $OPT/ScanAndFix/servermode.sh"; fi; }
restore_file() {   # put back what backup_file kept
  local f=$1 b="$BK/files$1"
  if [ -e "$b.absent" ]; then rm -f "$f" "$b.absent"; elif [ -e "$b" ]; then cp -a "$b" "$f"; else return 1; fi
}
py() { command -v python3 >/dev/null 2>&1; }
netguard() {   # run the network watcher's command line
  local g=$OPT/ScanAndFix/netguard.py; [ -f "$g" ] || g=$HERE/netguard.py
  if ! py || [ ! -f "$g" ]; then echo "  The network watch isn't installed (it needs python3)."; return 1; fi
  python3 "$g" "$@"
}

# ---------- what is on this computer ----------
session_ports() {   # the SSH port(s) people are connected through right now
  { for c in "${UNBRICK_SSH:-}" "${SSH_CONNECTION:-}"; do [ -n "$c" ] && echo "$c" | awk '{print $4}'; done
    ss -Htnp state established 2>/dev/null | awk '/"sshd/ {n = split($3, a, ":"); print a[n]}'
  } | grep -E '^[0-9]+$' | sort -un | tr '\n' ' '
}
ssh_ports() {   # SSH's own ports plus the ones in use
  { session_ports | tr ' ' '\n'
    sshd -T 2>/dev/null | awk '$1 == "port" {print $2}'
    ss -Hltnp 2>/dev/null | awk '/"sshd/ {n = split($4, a, ":"); print a[n]}'
  } | grep -E '^[0-9]+$' | sort -un | tr '\n' ' '
}
listen_ports() {   # "port/proto" for everything listening that can be reached from outside
  ss -Hltun 2>/dev/null | awk '{
      n = split($5, a, ":"); port = a[n]; host = substr($5, 1, length($5) - length(port) - 1)
      if (port !~ /^[0-9]+$/) next
      if (host ~ /^(127\.|\[::1\]|::1$|\[::ffff:127\.)/ || host ~ /%lo$/) next
      print port "/" $1 }' | sort -t/ -k1,1n -u | tr '\n' ' '
}
real_user() {   # a person's account (not a system one): uid 1000+ or a home under /home
  [ "$1" -ne 0 ] && [ "$1" -ne 65534 ] && { [ "$1" -ge 1000 ] || case $2 in /home/*) true;; *) false;; esac; }
}
key_check() {   # sets KEY_USERS (accounts other than root with an SSH key), ME_HAS_KEY, ADMIN_KEY
  local akf u uid home shell f has me=${SUDO_USER:-root}
  akf=$(sshd -T 2>/dev/null | awk '$1 == "authorizedkeysfile" {$1 = ""; print}')
  [ -n "$akf" ] || akf=".ssh/authorized_keys .ssh/authorized_keys2"
  KEY_USERS=0; ME_HAS_KEY=no; ADMIN_KEY=no
  while IFS=: read -r u _ uid _ _ home shell; do
    case $shell in *nologin|*/false|"") continue;; esac
    case $uid in ''|*[!0-9]*) continue;; esac
    real_user "$uid" "$home" || [ "$uid" -eq 0 ] || continue
    has=no
    for f in $akf; do
      [ "$f" = none ] && continue
      f=$(printf '%s' "$f" | sed -e "s#%h#$home#g" -e "s#%u#$u#g" -e 's#%%#%#g')
      case $f in /*) ;; *) f="$home/$f";; esac
      if grep -Eqs '^[^#]*(ssh-(rsa|ed25519|dss)|ecdsa-sha2-|sk-(ssh|ecdsa)-)' "$f"; then has=yes; break; fi
    done
    [ "$has" = yes ] || continue
    [ "$u" = "$me" ] && ME_HAS_KEY=yes
    if [ "$uid" -ne 0 ]; then
      KEY_USERS=$((KEY_USERS + 1))
      if id -nG "$u" 2>/dev/null | grep -Eqw 'sudo|wheel|admin' || sudo -l -U "$u" 2>/dev/null | grep -q 'may run'; then ADMIN_KEY=yes; fi
    fi
  done < <(getent passwd 2>/dev/null)
}
other_admin() {   # someone other than root can log in and use sudo
  local u uid home shell
  while IFS=: read -r u _ uid _ _ home shell; do
    case $shell in *nologin|*/false|"") continue;; esac
    case $uid in ''|*[!0-9]*) continue;; esac
    real_user "$uid" "$home" || continue
    if id -nG "$u" 2>/dev/null | grep -Eqw 'sudo|wheel|admin' || sudo -l -U "$u" 2>/dev/null | grep -q 'may run'; then return 0; fi
  done < <(getent passwd 2>/dev/null)
  return 1
}
in_session() { [ -n "${UNBRICK_SSH:-}${SSH_CONNECTION:-}" ] || [ -n "$(session_ports)" ]; }
fw_kind() {   # UNBRICK_FIREWALL=nft prefers nftables even when ufw is installed
  if [ "${UNBRICK_FIREWALL:-}" = nft ] && command -v nft >/dev/null 2>&1; then echo nft
  elif systemctl is-active -q firewalld 2>/dev/null; then echo firewalld
  elif command -v ufw >/dev/null 2>&1; then echo ufw
  elif command -v nft >/dev/null 2>&1; then echo nft
  else echo none; fi
}
ufw_active() { ufw status 2>/dev/null | head -1 | grep -q 'Status: active'; }

# ---------- 2-minute safety timer ----------
# A fixed clock time, not "2 minutes from now": every "systemctl daemon-reload" (apt upgrades run one)
# restarts relative timers, which could put the rollback off forever. The network watch is a second net:
# it runs the rollback itself if the deadline passes.
guard_arm() {
  [ -f "$OPT/ScanAndFix/servermode.sh" ] || return 1
  local due; due=$(( $(date +%s) + GUARD_SECS ))
  delst rolled_back
  echo "$due" > "$ST/pending"
  unit_write unbrick-server-rollback.service <<EOF
[Unit]
Description=Unbrick server mode: undo SSH and firewall changes nobody confirmed
[Service]
Type=oneshot
ExecStart=/bin/bash $OPT/ScanAndFix/servermode.sh rollback
EOF
  unit_write unbrick-server-rollback.timer <<EOF
[Unit]
Description=Unbrick server mode: 2-minute safety timer
[Timer]
OnCalendar=$(date -d "@$due" '+%Y-%m-%d %H:%M:%S')
AccuracySec=1s
EOF
  unit_write unbrick-server-guard.service <<EOF
[Unit]
Description=Unbrick server mode: at start-up, undo SSH and firewall changes nobody confirmed
After=network.target
[Service]
Type=oneshot
ExecStart=/bin/bash $OPT/ScanAndFix/servermode.sh rollback
[Install]
WantedBy=multi-user.target
EOF
  q systemctl daemon-reload
  q systemctl enable unbrick-server-guard.service
  q systemctl restart unbrick-server-rollback.timer
  systemctl is-active -q unbrick-server-rollback.timer
}
guard_clear() {
  rm -f "$ST/pending"
  q systemctl stop unbrick-server-rollback.timer
  q systemctl disable unbrick-server-guard.service
}

# ---------- 1. ActiveRepair ----------
ar_on() {
  if systemctl is-enabled -q activerepair.timer 2>/dev/null; then
    [ -n "$(getst ar)" ] || setst ar was-on
    say "  already on"; return
  fi
  # it moves logs and temp files into memory and switches swap off: right for an SD card, harmful on a server with a real disk
  case "$(lsblk -nrspo NAME "$(findmnt -n -o SOURCE --target / | sed 's/\[.*//')" 2>/dev/null)" in *mmcblk*) ;; *)
    say "  not needed: this computer doesn't run from an SD card"; return;; esac
  local ar=$SRC/ScanAndFix/activerepair.sh; [ -f "$ar" ] || ar=$OPT/ScanAndFix/activerepair.sh
  [ -f "$ar" ] || { warn "activerepair.sh is missing from the stick, so SD card care was skipped."; return; }
  bash "$ar" on 2>>"$LOG" | sed 's/^/    /'
  if systemctl is-enabled -q activerepair.timer 2>/dev/null; then setst ar ours; say "  ActiveRepair is on"
  else warn "ActiveRepair didn't start. Details are in $LOG"; fi
}
ar_off() {
  if [ "$(getst ar)" = ours ]; then
    local ar=/usr/local/sbin/activerepair; [ -f "$ar" ] || ar=$OPT/ScanAndFix/activerepair.sh
    if [ -f "$ar" ]; then bash "$ar" off 2>>"$LOG" | sed 's/^/    /'; else warn "could not find ActiveRepair to switch it off"; fi
  elif [ "$(getst ar)" = was-on ]; then say "  left on (it was on before server mode)"
  else say "  nothing to undo"; fi
  delst ar
}

# ---------- 2. Unbrick Live from /opt/unbrick ----------
install_opt() {
  local f a sc need have miss=""
  [ -d "$OPT" ] || setst opt_created yes
  mkdir -p "$OPT/ScanAndFix" "$OPT/Tools/Linux" "$OPT/Quarantine" "$OPT/Reports" "$OPT/Prepared" || return 1
  chmod 700 "$OPT/Quarantine" "$OPT/Prepared"
  [ "$SRC" = "$OPT" ] && return 0
  for f in $FILES; do
    [ "$(getst opt_created)" = yes ] || backup_file "$OPT/ScanAndFix/$f"
    if [ -f "$SRC/ScanAndFix/$f" ]; then put "$SRC/ScanAndFix/$f" "$OPT/ScanAndFix/$f" && chmod 755 "$OPT/ScanAndFix/$f"; else miss="$miss $f"; fi
  done
  [ -z "$miss" ] || warn "missing on the stick:$miss"
  a=$(uname -m); sc=$SRC/Tools/Linux/clamav-$a
  need=$(du -smc "$sc" "$SRC/Tools/clamav-db" 2>/dev/null | tail -1 | cut -f1); have=$(df -Pm "$OPT" | awk 'NR==2 {print $4}')
  if [ "${need:-0}" -gt $(( ${have:-0} - 300 )) ]; then
    warn "not enough room in /opt for the virus scanner (${need} MB); Live will run without virus scanning"
  else
    if [ -d "$sc" ]; then mkdir -p "$OPT/Tools/Linux/clamav-$a" && q cp -a "$sc/." "$OPT/Tools/Linux/clamav-$a/" && say "  portable virus scanner copied"
    else say "  no portable virus scanner for this processor on the stick (uses an installed ClamAV if there is one)"; fi
    if [ -d "$SRC/Tools/clamav-db" ]; then mkdir -p "$OPT/Tools/clamav-db" && q cp -a "$SRC/Tools/clamav-db/." "$OPT/Tools/clamav-db/" && say "  virus definitions copied"
    else say "  no virus definitions on the stick yet (Prepare downloads them)"; fi
    mkdir -p "$OPT/Tools/clamav-db"
    getent passwd clamav >/dev/null 2>&1 && chown -R clamav "$OPT/Tools/clamav-db"   # freshclam runs as clamav
  fi
  f=$SRC/Vault/$(hostname -s 2>/dev/null); [ -d "$f" ] && mkdir -p "$OPT/Vault" && q cp -a "$f" "$OPT/Vault/" && say "  reference-file originals copied (for unlocking)"
  echo "$SRC" > "$ST/stick-path"
  return 0
}
live_on() {
  if ! install_opt; then warn "could not create $OPT (disk full or read-only?), so Live, the nightly prepare and the safety timer were skipped"; return 1; fi
  say "  installed in $OPT"
  if [ ! -e "$LINK" ]; then ln -s "$OPT/ScanAndFix/servermode.sh" "$LINK" && setst link yes; fi
  if ! py; then warn "python3 is missing, so Unbrick Live can't run. Install it (apt install python3) and run on again."; return 0; fi
  if ! command -v inotifywait >/dev/null 2>&1 && command -v apt-get >/dev/null 2>&1; then
    say "  installing inotify-tools (Live needs it)"
    DEBIAN_FRONTEND=noninteractive q timeout 900 apt-get install -y -qq -o DPkg::Lock::Timeout=120 inotify-tools && setst inotify_ours yes
  fi
  command -v inotifywait >/dev/null 2>&1 || warn "inotify-tools is missing and couldn't be installed (no internet?), so Live can't watch yet"
  unit_write unbrick-live.service <<EOF
[Unit]
Description=Unbrick Live: fixes damage the moment it happens
After=network.target
[Service]
ExecStart=$(command -v python3) -u $OPT/ScanAndFix/live.py $OPT
Restart=on-failure
RestartSec=15
[Install]
WantedBy=multi-user.target
EOF
  q systemctl daemon-reload; q systemctl enable unbrick-live.service; q systemctl restart unbrick-live.service
  sleep 3
  if systemctl is-active -q unbrick-live.service; then say "  Unbrick Live is running (restarts itself if it stops)"
  else warn "Unbrick Live didn't start; it keeps retrying. Details: journalctl -u unbrick-live"; fi
}

# ---------- 3. nightly prepare ----------
nightly_on() {
  [ -f "$OPT/ScanAndFix/prepare.sh" ] || { warn "prepare.sh isn't installed, so the nightly prepare was skipped"; return; }
  unit_write unbrick-nightly-prepare.service <<EOF
[Unit]
Description=Unbrick: Prepare (store what's needed to repair this computer offline)
[Service]
Type=oneshot
Nice=10
IOSchedulingClass=idle
ExecStart=/bin/bash $OPT/ScanAndFix/servermode.sh nightly
EOF
  unit_write unbrick-nightly-prepare.timer <<EOF
[Unit]
Description=Unbrick: Prepare every night at 03:30
[Timer]
OnCalendar=*-*-* 03:30:00
Persistent=true
[Install]
WantedBy=timers.target
EOF
  q systemctl daemon-reload; q systemctl enable --now unbrick-nightly-prepare.timer
  if systemctl is-active -q unbrick-nightly-prepare.timer; then say "  every night at 03:30 (onto the stick if it's plugged in, else $OPT/Prepared)"
  else warn "the nightly timer didn't start. Details are in $LOG"; fi
}
do_nightly() {
  local stick where
  stick=$(cat "$ST/stick-path" 2>/dev/null)
  if [ -n "$stick" ] && [ "$stick" != "$OPT" ] && [ -f "$stick/ScanAndFix/prepare.sh" ] && [ -w "$stick" ]; then where=$stick; else where=$OPT; fi
  [ -f "$where/ScanAndFix/prepare.sh" ] || { say "WARNING: prepare.sh is missing, nothing was prepared. Run server mode on again from the stick."; return 0; }
  note "nightly prepare started"
  MODE=auto bash "$where/ScanAndFix/prepare.sh" 2>&1 | scrub >>"$ST/nightly.log"
  date '+%F %T' > "$ST/last-prepare"
  if [ "$where" = "$OPT" ]; then say "Nightly prepare finished (stored in $OPT/Prepared; the stick wasn't plugged in)"
  else say "Nightly prepare finished (stored on the stick)"; fi
  return 0
}

# ---------- 4. security updates ----------
upd_on() {
  command -v apt-get >/dev/null 2>&1 || { say "  skipped: not a Debian-family system (no apt)"; return; }
  if ! dpkg-query -W -f='${Status}' unattended-upgrades 2>/dev/null | grep -q 'install ok installed'; then
    say "  installing unattended-upgrades"
    if DEBIAN_FRONTEND=noninteractive q timeout 900 apt-get install -y -qq -o DPkg::Lock::Timeout=120 unattended-upgrades; then setst uu_ours yes
    else warn "couldn't install unattended-upgrades (no internet?). Run on again when online."; return; fi
  fi
  backup_file "$APT_CONF"
  printf '%s\nAPT::Periodic::Update-Package-Lists "1";\nAPT::Periodic::Unattended-Upgrade "1";\n' "// $MARK: security updates install themselves every day" > "$APT_CONF"
  local t
  for t in apt-daily.timer apt-daily-upgrade.timer; do
    [ -n "$(getst "en_$t")" ] || setst "en_$t" "$(systemctl is-enabled "$t" 2>/dev/null || echo unknown)"
    q systemctl enable --now "$t"
  done
  if apt-config dump 2>/dev/null | grep -q 'APT::Periodic::Unattended-Upgrade "1"'; then say "  security updates install themselves every day"
  else warn "automatic updates may not be active. Details are in $LOG"; fi
}
upd_off() {
  local t s
  if [ -f "$BK/files$APT_CONF.absent" ]; then rm -f "$APT_CONF"; rm -f "$BK/files$APT_CONF.absent"
  elif [ -f "$BK/files$APT_CONF" ]; then cp -a "$BK/files$APT_CONF" "$APT_CONF"; fi
  for t in apt-daily.timer apt-daily-upgrade.timer; do
    s=$(getst "en_$t"); case $s in disabled|masked) q systemctl disable --now "$t";; esac; delst "en_$t"
  done
  if [ "$(getst uu_ours)" = yes ]; then
    DEBIAN_FRONTEND=noninteractive q timeout 600 apt-get remove -y -qq -o DPkg::Lock::Timeout=120 unattended-upgrades && say "  removed unattended-upgrades (server mode had installed it)"
    delst uu_ours
  fi
  say "  update settings put back"
}

# ---------- 5. SSH ----------
ssh_reload() {
  local u
  for u in ssh.service sshd.service; do systemctl is-active -q "$u" && { q systemctl reload "$u" || q systemctl restart "$u"; return; }; done
  return 0   # socket-activated SSH reads its settings for each new login
}
ssh_effective() { sshd -T 2>/dev/null | awk -v k="$1" '$1 == k {print $2; exit}'; }
ssh_listening() { local p; for p in $(session_ports); do ss -Hltn "sport = :$p" 2>/dev/null | grep -q . || return 1; done; return 0; }
ssh_on() {
  if ! command -v sshd >/dev/null 2>&1; then say "  skipped: no SSH server on this computer"; return 0; fi
  key_check
  local keyonly=yes rootoff=yes kbd=KbdInteractiveAuthentication conf method
  if [ "$KEY_USERS" -eq 0 ]; then keyonly=no
    warn "no account has an SSH key, so password login stays on (turning it off would lock everyone out). Add a key with ssh-copy-id, then run on again."
  elif in_session && [ "$ME_HAS_KEY" = no ]; then keyonly=no
    warn "your account has no SSH key, so password login stays on to keep you in. Add your key (ssh-copy-id), then run on again."
  elif [ "$ADMIN_KEY" = no ] && ! { in_session && [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != root ]; }; then keyonly=no
    warn "no account with an SSH key can use sudo, so password login stays on (you could no longer manage this computer remotely)."
  fi
  if in_session && [ "${SUDO_USER:-root}" = root ]; then rootoff=no
    warn "you are logged in over SSH as root, so root login stays on to keep you in. Log in as a normal user with sudo, then run on again."
  elif ! { in_session && [ -n "${SUDO_USER:-}" ]; } && ! other_admin; then rootoff=no
    warn "no account other than root can use sudo, so root login stays on."
  fi
  [ "$keyonly$rootoff" = nono ] && { say "  SSH settings left as they are"; return 0; }
  sshd -T 2>/dev/null | grep -q '^kbdinteractiveauthentication' || kbd=ChallengeResponseAuthentication
  conf="$MARK (servermode.sh). Removed by: servermode.sh off"
  [ "$rootoff" = yes ] && conf="$conf
PermitRootLogin no"
  [ "$keyonly" = yes ] && conf="$conf
PubkeyAuthentication yes
PasswordAuthentication no
$kbd no"
  backup_file "$SSHD_MAIN"; backup_file "$SSHD_DROPIN"
  ssh_strip
  if [ -d "$(dirname "$SSHD_DROPIN")" ] && grep -Eqi '^[[:space:]]*Include[[:space:]].*sshd_config\.d' "$SSHD_MAIN"; then
    printf '%s\n' "$conf" > "$SSHD_DROPIN"; chmod 644 "$SSHD_DROPIN"; method=dropin
    if ! ssh_ok "$keyonly" "$rootoff"; then rm -f "$SSHD_DROPIN"; method=""; fi
  fi
  if [ -z "${method:-}" ]; then   # older systems: our lines go first in the main file (the first setting wins)
    { printf '# >>> %s\n%s\n# <<< %s\n' "$MARK" "$conf" "$MARK"; cat "$SSHD_MAIN"; } > "$SSHD_MAIN.new.$$" && cat "$SSHD_MAIN.new.$$" > "$SSHD_MAIN"; rm -f "$SSHD_MAIN.new.$$"; method=block
    if ! ssh_ok "$keyonly" "$rootoff"; then ssh_strip; warn "this SSH server didn't accept the new settings, so SSH was left as it was"; return 0; fi
  fi
  setst ssh_method "$method"
  ssh_reload; sleep 1
  if ! ssh_listening; then
    ssh_restore; warn "SSH stopped listening after the change, so it was undone straight away"; return 0; fi
  [ "$rootoff" = yes ] && say "  root can no longer log in over SSH"
  [ "$keyonly" = yes ] && say "  SSH login is key-only now ($KEY_USERS account(s) have a key; passwords no longer work over SSH)"
  say "  original settings backed up"
}
ssh_ok() {   # the new settings are valid and really in effect
  sshd -t >>"$LOG" 2>&1 || return 1
  [ "$1" = no ] || [ "$(ssh_effective passwordauthentication)" = no ] || return 1
  [ "$2" = no ] || [ "$(ssh_effective permitrootlogin)" = no ] || return 1
  return 0
}
ssh_strip() {
  if grep -q "^# >>> $MARK" "$SSHD_MAIN" 2>/dev/null; then
    sed "/^# >>> $MARK/,/^# <<< $MARK/d" "$SSHD_MAIN" > "$SSHD_MAIN.new.$$" && cat "$SSHD_MAIN.new.$$" > "$SSHD_MAIN"; rm -f "$SSHD_MAIN.new.$$"
  fi
  [ -f "$SSHD_DROPIN" ] && grep -q "^$MARK" "$SSHD_DROPIN" && rm -f "$SSHD_DROPIN"
  return 0
}
ssh_restore() {
  [ -n "$(getst ssh_method)" ] || { grep -q "^# >>> $MARK" "$SSHD_MAIN" 2>/dev/null || [ -f "$SSHD_DROPIN" ] || return 1; }
  ssh_strip
  if ! sshd -t >>"$LOG" 2>&1 && [ -f "$BK/files$SSHD_MAIN" ]; then cp -a "$BK/files$SSHD_MAIN" "$SSHD_MAIN"; fi
  [ -f "$BK/files$SSHD_DROPIN" ] && cp -a "$BK/files$SSHD_DROPIN" "$SSHD_DROPIN"
  delst ssh_method; ssh_reload
  return 0
}

# ---------- 6. firewall ----------
fw_on() {
  local kind sp lp p proto allow4="" tcp="" udp="" sess
  kind=$(fw_kind); sp=$(ssh_ports); [ -n "$sp" ] || sp=22; lp=$(listen_ports); sess=$(session_ports)
  for p in $sess; do case " $sp " in *" $p "*) ;; *) sp="$sp $p";; esac; done   # the session's port is always allowed
  case $kind in
    firewalld) say "  firewalld already manages the firewall here; left as it is"; return 0;;
    none) warn "no firewall tool found. Install one (apt install ufw) and run on again."; return 0;;
  esac
  setst fw "$kind"
  if [ "$kind" = ufw ]; then
    if [ -z "$(getst ufw_was)" ]; then ufw_active && setst ufw_was active || setst ufw_was inactive; fi
    mkdir -p "$BK/ufw"; [ -f "$BK/ufw/.saved" ] || { q cp -a /etc/ufw/. "$BK/ufw/" && { [ -f /etc/default/ufw ] && cp -a /etc/default/ufw "$BK/ufw/default-ufw"; touch "$BK/ufw/.saved"; }; }
    if ufw_active && ufw status verbose 2>/dev/null | grep -q 'deny (incoming)'; then
      say "  ufw was already on and closed to the outside: kept your rules, made sure SSH is allowed"
    else
      for p in $lp; do q ufw allow "$p" comment 'Unbrick: was listening' || q ufw allow "$p"; done
      q ufw default deny incoming; q ufw default allow outgoing
    fi
    for p in $sp; do q ufw allow "$p/tcp" comment 'Unbrick: SSH' || q ufw allow "$p/tcp"; done
    q ufw --force enable
    ufw_active || { fw_restore; warn "ufw wouldn't switch on, so the firewall was left as it was. Details are in $LOG"; return 0; }
    for p in $sess; do
      ufw status 2>/dev/null | awk '{print $1}' | grep -qx "$p/tcp" || { fw_restore; warn "couldn't confirm your SSH port is open, so the firewall change was undone"; return 0; }
    done
  else
    tcp=$(printf '%s\n' $sp $lp | sed -n -e 's#/tcp$##p' -e '/^[0-9][0-9]*$/p' | sort -un | paste -sd, - | sed 's/,/, /g')
    udp=$(printf '%s\n' $lp | sed -n 's#/udp$##p' | sort -un | paste -sd, - | sed 's/,/, /g')
    backup_file "$NFT_FILE"; q sh -c 'nft list ruleset > "$1"' _ "$BK/nft-ruleset.before"
    {
      echo "$MARK firewall: replies, SSH and the services that were already listening stay open."
      echo "table inet $FW_TABLE {}"
      echo "delete table inet $FW_TABLE"
      echo "table inet $FW_TABLE {"
      echo "  chain input {"
      echo "    type filter hook input priority 0; policy drop;"
      echo "    ct state established,related accept"
      echo "    ct state invalid drop"
      echo "    iifname \"lo\" accept"
      echo "    meta l4proto { icmp, ipv6-icmp } accept"
      echo "    udp dport { 68, 546 } accept"
      [ -n "$tcp" ] && echo "    tcp dport { $tcp } accept"
      [ -n "$udp" ] && echo "    udp dport { $udp } accept"
      echo "  }"
      echo "}"
    } > "$NFT_FILE.new"
    if ! q nft -c -f "$NFT_FILE.new"; then rm -f "$NFT_FILE.new"; warn "nftables refused the firewall rules, so the firewall was left as it was. Details are in $LOG"; return 0; fi
    mv -f "$NFT_FILE.new" "$NFT_FILE"
    unit_write unbrick-firewall.service <<EOF
[Unit]
Description=Unbrick server mode firewall (nftables)
Wants=network-pre.target
Before=network-pre.target
After=nftables.service
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=$(command -v nft) -f $NFT_FILE
ExecStop=$(command -v nft) delete table inet $FW_TABLE
[Install]
WantedBy=multi-user.target
EOF
    q systemctl daemon-reload; q systemctl enable unbrick-firewall.service
    q systemctl restart unbrick-firewall.service
    if ! nft list table inet "$FW_TABLE" >/dev/null 2>&1; then fw_restore; warn "the nftables firewall didn't load, so it was left off. Details are in $LOG"; return 0; fi
    for p in $sess; do
      nft list table inet "$FW_TABLE" 2>/dev/null | grep -E 'tcp dport' | grep -Eq "[{ ,]$p[,} ]" || { fw_restore; warn "couldn't confirm your SSH port is open, so the firewall change was undone"; return 0; }
    done
  fi
  sp=${sp# }; sp=${sp% }; lp=${lp% }
  say "  firewall on ($kind): open for replies, SSH ($sp) and what was already listening (${lp:-nothing else}); everything else coming in is blocked"
}
fw_restore() {
  local kind; kind=$(getst fw)
  case $kind in
    ufw)
      q ufw --force disable
      if [ -f "$BK/ufw/.saved" ]; then
        q cp -a "$BK/ufw/." /etc/ufw/; rm -f /etc/ufw/.saved /etc/ufw/default-ufw
        [ -f "$BK/ufw/default-ufw" ] && cp -a "$BK/ufw/default-ufw" /etc/default/ufw
      fi
      [ "$(getst ufw_was)" = active ] && q ufw --force enable
      rm -rf "$BK/ufw"; delst ufw_was;;
    nft)
      q systemctl disable --now unbrick-firewall.service
      nft list table inet "$FW_TABLE" >/dev/null 2>&1 && q nft delete table inet "$FW_TABLE"
      unit_remove unbrick-firewall.service; rm -f "$NFT_FILE"; rm -f "$BK/files$NFT_FILE.absent";;
    *) return 1;;
  esac
  delst fw; return 0
}

# ---------- 7. network watch ----------
watch_on() {
  if ! py || [ ! -f "$OPT/ScanAndFix/netguard.py" ]; then warn "the network watch needs python3 and netguard.py; skipped"; return; fi
  if ! command -v nft >/dev/null 2>&1; then say "  note: nftables isn't installed, so the watch can alert but can't cut programs off (apt install nftables)"; fi
  python3 "$OPT/ScanAndFix/netguard.py" baseline | sed 's/^/  /'
  unit_write unbrick-netguard.service <<EOF
[Unit]
Description=Unbrick server mode: network watch and tripwire
After=network.target
[Service]
ExecStart=$(command -v python3) -u $OPT/ScanAndFix/netguard.py run
Restart=on-failure
RestartSec=5
Nice=5
[Install]
WantedBy=multi-user.target
EOF
  q systemctl daemon-reload; q systemctl enable unbrick-netguard.service; q systemctl restart unbrick-netguard.service
  sleep 2
  if systemctl is-active -q unbrick-netguard.service; then say "  watching outbound connections; the tripwire is armed"
  else warn "the network watch didn't start; it keeps retrying. Details: journalctl -u unbrick-netguard"; fi
}

# ---------- commands ----------
plan() {
  key_check
  say "Server mode would (nothing is changed now):"
  say "  1. turn on ActiveRepair (SD card care, only if this computer runs from an SD card)"
  say "  2. run Unbrick Live as a service from $OPT"
  say "  3. prepare every night at 03:30"
  command -v apt-get >/dev/null 2>&1 && say "  4. install security updates automatically" || say "  4. (no apt: automatic updates skipped)"
  if [ "$KEY_USERS" -gt 0 ]; then say "  5. SSH: key-only login ($KEY_USERS account(s) have a key), no root login"
  else say "  5. SSH: no root login; password login stays on (no account has an SSH key)"; fi
  local sp lp; sp=$(ssh_ports); [ -n "$sp" ] || sp=22; lp=$(listen_ports)
  say "  6. firewall ($(fw_kind)): keep open replies, SSH (${sp% }) and what is listening (${lp% }); block other incoming"
  say "  7. watch outbound connections; cut unknown programs off if the tripwire fires"
  say "  SSH and firewall changes undo themselves after 2 minutes unless confirmed."
}
do_on() {
  if [ "${MODE:-ask}" = scan ]; then plan; return 0; fi
  if [ "$SRC" = "$OPT" ] && [ ! -f "$OPT/ScanAndFix/live.py" ]; then say "Run this from the Unbrick stick."; return 1; fi
  ask "Turn on server mode? (SSH and firewall changes undo themselves after 2 minutes unless you confirm)" || { say "Nothing was changed."; return 1; }
  trap '' HUP PIPE      # a dropped SSH connection must not stop it half-way (the safety timer covers the rest)
  mkdir -p "$BK"; chmod 700 "$BK"; [ -n "$(getst on)" ] || setst on "$(date '+%F %T')"
  say "[1/7] ActiveRepair (SD card care)"; ar_on
  say "[2/7] Unbrick Live as a service"; live_on; local opt_ok=$?
  say "[3/7] Prepare every night"; nightly_on
  say "[4/7] Automatic security updates"; upd_on
  if [ $opt_ok -ne 0 ] || ! guard_arm; then
    warn "the 2-minute safety timer couldn't be set, so SSH and the firewall were NOT changed"
    say "[5/7] SSH login"; say "  skipped (no safety timer)"
    say "[6/7] Firewall"; say "  skipped (no safety timer)"
  else
    say "[5/7] SSH login"; ssh_on
    say "[6/7] Firewall"; fw_on
  fi
  say "[7/7] Network watch and tripwire"; watch_on
  echo
  if [ -z "$(getst ssh_method)" ] && [ -z "$(getst fw)" ]; then guard_clear; fi
  if [ -f "$ST/pending" ]; then
    say "Server mode is ON ($WARN warning(s))."
    if command -v sshd >/dev/null 2>&1; then say "IMPORTANT: within 2 minutes, open a NEW SSH window and check you can still log in. Then run:"
    else say "IMPORTANT: within 2 minutes, check that others can still reach what this computer offers. Then run:"; fi
    say "    $(me_cmd) confirm"
    say "If you don't, the SSH and firewall changes undo themselves (everything else stays on)."
  else
    say "Server mode is ON ($WARN warning(s)). Status: $(me_cmd) status"
  fi
}
do_confirm() {
  if [ -f "$ST/pending" ]; then guard_clear; say "Confirmed: the SSH and firewall changes are kept."
  else say "Nothing is waiting to be confirmed."; fi
}
do_rollback() {   # from the safety timer, or at start-up
  [ -f "$ST/pending" ] || return 0
  local did=""
  fw_restore && did="firewall"
  ssh_restore && did="${did:+$did and }SSH"
  guard_clear
  setst rolled_back "$(date '+%F %T')"
  say "WARNING: server mode's ${did:-SSH and firewall} changes were not confirmed in time, so they were undone. Everything else stays on."
  wall "Unbrick server mode: the ${did:-SSH and firewall} changes were not confirmed within 2 minutes, so they were undone. Run 'servermode.sh on' again, then 'servermode.sh confirm'." 2>/dev/null
  return 0
}
do_off() {
  if [ ! -s "$ST/state" ] && [ ! -f "$ST/pending" ]; then say "Server mode isn't on. Nothing to undo."; return 0; fi
  trap '' HUP PIPE
  say "[1/7] Network watch"
  [ -f "$OPT/ScanAndFix/netguard.py" ] && py && python3 "$OPT/ScanAndFix/netguard.py" allow quiet | sed 's/^/  /'
  unit_remove unbrick-netguard.service; say "  stopped"
  say "[2/7] Firewall"; fw_restore && say "  put back as it was" || say "  nothing to undo"
  say "[3/7] SSH login"; ssh_restore && say "  SSH settings restored" || say "  nothing to undo"
  guard_clear; unit_remove unbrick-server-rollback.timer unbrick-server-rollback.service unbrick-server-guard.service
  say "[4/7] Automatic security updates"; upd_off
  say "[5/7] Nightly prepare"; unit_remove unbrick-nightly-prepare.timer unbrick-nightly-prepare.service; say "  stopped"
  say "[6/7] Unbrick Live service"; unit_remove unbrick-live.service; say "  stopped"
  if [ "$(getst inotify_ours)" = yes ]; then DEBIAN_FRONTEND=noninteractive q timeout 600 apt-get remove -y -qq -o DPkg::Lock::Timeout=120 inotify-tools; delst inotify_ours; fi
  say "[7/7] ActiveRepair"; ar_off
  local d
  # program copies go; anything that holds data (Prepared, Quarantine, Reports, Vault) is kept
  [ "$(getst link)" = yes ] && [ -L "$LINK" ] && rm -f "$LINK"
  if [ "$(getst opt_created)" = yes ]; then rm -rf "$OPT/ScanAndFix" "$OPT/Tools" "$NFT_FILE"
  else for d in $FILES; do restore_file "$OPT/ScanAndFix/$d"; done; fi
  local kept=""
  for d in Prepared Quarantine Reports Vault; do
    [ -d "$OPT/$d" ] || continue
    if [ -z "$(ls -A "$OPT/$d" 2>/dev/null)" ]; then rmdir "$OPT/$d"; else kept="$kept $OPT/$d"; fi
  done
  [ "$(getst opt_created)" = yes ] && rmdir "$OPT" 2>/dev/null
  local stamp; stamp=$(date +%Y%m%d-%H%M%S)
  [ -d "$BK" ] && mv "$BK" "$ST/backup-used-$stamp"
  mv -f "$ST/state" "$ST/state-used-$stamp"
  echo
  say "Server mode is OFF: everything it changed has been put back."
  [ -n "$kept" ] && say "Kept (they hold your data):$kept"
  return 0
}
yn() { if "$@"; then echo on; else echo off; fi; }
do_status() {
  local on left s pw rl
  on=$(getst on)
  if [ -n "$on" ]; then echo "Server mode: ON (since $on)"; else echo "Server mode: off"; fi
  echo "  ActiveRepair (SD card care): $(yn systemctl is-enabled -q activerepair.timer)"
  s=$(systemctl is-active unbrick-live.service 2>/dev/null); echo "  Unbrick Live: $( [ "$s" = active ] && echo running || echo "not running")"
  echo "  Nightly prepare (03:30): $(yn systemctl is-active -q unbrick-nightly-prepare.timer)$( [ -f "$ST/last-prepare" ] && echo ", last ran $(cat "$ST/last-prepare")")"
  if command -v apt-get >/dev/null 2>&1; then
    echo "  Automatic security updates: $(yn sh -c 'apt-config dump 2>/dev/null | grep -q "APT::Periodic::Unattended-Upgrade \"1\""')"; fi
  if command -v sshd >/dev/null 2>&1; then
    pw=$(ssh_effective passwordauthentication); rl=$(ssh_effective permitrootlogin)
    echo "  SSH: password login ${pw:-?}, root login ${rl:-?}"; fi
  s=$(getst fw); [ -n "$s" ] || s=$(fw_kind)
  case $s in
    ufw) echo "  Firewall (ufw): $(ufw_active && echo on || echo off)";;
    nft) echo "  Firewall (nftables): $(nft list table inet "$FW_TABLE" >/dev/null 2>&1 && echo on || echo off)";;
    firewalld) echo "  Firewall: managed by firewalld";;
    *) echo "  Firewall: no firewall tool";;
  esac
  s=$(systemctl is-active unbrick-netguard.service 2>/dev/null); echo "  Network watch: $( [ "$s" = active ] && echo running || echo "not running")"
  [ "$s" = active ] || [ -n "$on" ] && netguard status 2>/dev/null | sed 's/^/    /'
  if [ -f "$ST/pending" ]; then
    left=$(( $(cat "$ST/pending") - $(date +%s) )); [ "$left" -lt 0 ] && left=0
    echo "  WAITING FOR CONFIRMATION: the SSH and firewall changes undo themselves in ${left}s unless you run: $(me_cmd) confirm"
  elif [ -n "$(getst rolled_back)" ]; then
    echo "  WARNING: the SSH and firewall changes were undone at $(getst rolled_back) because nobody confirmed them. Run on again to retry."
  fi
}

# ---------- run ----------
if command -v flock >/dev/null 2>&1 && exec 9>>"$ST/lock"; then
  case $ACT in
    status|nightly) ;;
    rollback) flock -w 900 9 ;;
    confirm) flock -w 60 9 ;;
    *) flock -w 5 9 || { echo "Server mode is busy with another change right now. Wait a minute and try again."; exit 1; } ;;
  esac
fi
case $ACT in      # the app reads the exit code: anything but 0 means it did not happen
  on) do_on; exit $?;;
  off) do_off;;
  status) do_status;;
  confirm) do_confirm;;
  rollback) do_rollback;;
  nightly) do_nightly;;
  allow-network) netguard allow; exit $?;;
  block)
    if [ -z "$ARG" ]; then echo "Say which program to cut off, for example: $(me_cmd) block /tmp/suspicious"; exit 1; fi
    netguard block "$ARG"; exit $?;;
esac
exit 0
