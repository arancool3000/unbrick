#!/bin/bash
# Prepare this computer (Linux, Raspberry Pi) while it is HEALTHY, so a later disaster can be undone
# even with no internet. Like installing printer drivers once so next time just works.
#   sudo bash prepare.sh
# Stores on the stick, under Prepared/<computer>/:
#   1. a copy of every installed software package -> reinstall any broken program offline
#   2. the disk layout, the boot files and a known-good copy of the startup disk list and sudo settings
#                                                    -> rebuild a computer that won't start, restore admin rights
#   3. repair data for the user's files and settings -> heal scrambled files offline (Protect)
#   4. fresh virus definitions
# Nothing on the computer is changed except a small marker file saying when it was prepared.
# A failing part is reported in one plain line and the rest carries on; raw errors go to Reports/details/.
if [ "$(id -u)" != 0 ]; then
  if command -v sudo >/dev/null 2>&1 && sudo -v 2>/dev/null; then exec sudo MODE="${MODE:-ask}" bash "$0" "$@" 2>/dev/null; fi
  echo "Preparing needs administrator rights, and sudo isn't working here. Log in as root and run it again."; exit 1
fi
STICK="$(cd "$(dirname "$0")/.." 2>/dev/null && pwd)"
[ -n "$STICK" ] && [ -d "$STICK/ScanAndFix" ] || { echo "Could not find the Unbrick stick's folders. Run this from the stick."; exit 1; }
cd / 2>/dev/null
export LC_ALL=C DEBIAN_FRONTEND=noninteractive
HOST=$(hostname 2>/dev/null || cat /proc/sys/kernel/hostname 2>/dev/null); HOST=${HOST:-computer}
P="$STICK/Prepared/$HOST"
if ! { mkdir -p "$P" && : >>"$P/.write-test" && rm -f "$P/.write-test"; } 2>/dev/null; then
  echo "The stick can't be written to (full or read-only), so nothing could be prepared. Free some space on it and try again."; exit 1
fi
mkdir -p "$STICK/Reports/details" 2>/dev/null
EL="$STICK/Reports/details/prepare-$HOST.log"
if { : >>"$EL"; } 2>/dev/null; then exec 2>>"$EL"; else exec 2>/dev/null; fi
say_() { printf '%s\n' "$*"; }
have() { command -v "$1" >/dev/null 2>&1; }
T() { local s=$1; shift; if have timeout; then timeout "$s" "$@"; else "$@"; fi; }
free_mb() { df -Pm "$STICK" 2>/dev/null | awk 'NR==2{print $4+0}'; }
net_ok() {   # ping is blocked on some networks, so also try a plain connection
  T 4 ping -c1 -W3 1.1.1.1 >/dev/null 2>&1 || T 5 bash -c 'exec 9<>/dev/tcp/1.1.1.1/443' 2>/dev/null || T 5 bash -c 'exec 9<>/dev/tcp/9.9.9.9/443' 2>/dev/null
}
NET=""; net_ok && NET=1; PART=""

say_ "[1/4] Software packages (for offline reinstall)"
if ! have apt-get || ! have dpkg-query; then say_ "  skipped: not a Debian-family system"
elif [ -z "$NET" ]; then say_ "  skipped: needs the internet"
elif ! mkdir -p "$P/debs" 2>/dev/null || ! cd "$P/debs" 2>/dev/null; then say_ "  skipped: could not make a folder on the stick"
else
  pk=$(dpkg-query -W -f='${db:Status-Abbrev} ${binary:Package}=${Version}\n' 2>/dev/null | awk '$1=="ii"{print $2}')
  # one package that can't be downloaded (installed by hand, or an old version) would stop all the others: leave those out
  all=$(printf '%s\n' "$pk" | grep -c .)
  can=$(T 300 apt-cache policy $(printf '%s\n' "$pk" | sed 's/=.*//') 2>/dev/null | awk '/^[^ ]/{n=$1; sub(/:$/,"",n); on=0; next} /^ \*\*\* /{v=$2; on=1; next} /^     [^ ]/{on=0; next} on && $1 ~ /^-?[0-9]+$/ && $2 != "/var/lib/dpkg/status"{print n "=" v; on=0}')
  [ -n "$can" ] && pk=$can
  left=$(( all - $(printf '%s\n' "$pk" | grep -c .) )); [ "$left" -gt 0 ] && say_ "  $left package(s) can't be downloaded any more (installed by hand, or updates are waiting): left out"
  need=$(T 300 apt-get --print-uris download $pk 2>/dev/null | awk '{s+=$3} END{print int(s/1048576)}')
  have_mb=$(free_mb); need=${need:-0}; have_mb=${have_mb:-0}
  say_ "  $(printf '%s\n' "$pk" | grep -c .) packages, about ${need} MB; ${have_mb} MB free on the stick"
  if [ "$need" -lt "$((have_mb - 500))" ]; then
    T 3600 apt-get download $pk >/dev/null 2>&1   # already-stored versions are skipped
    say_ "  stored $(ls ./*.deb 2>/dev/null | wc -l | tr -d ' ') packages ($(du -sh . 2>/dev/null | cut -f1))"
  else
    say_ "  WARNING: not enough room on the stick for every package; storing the core system only"
    T 3600 apt-get download $(dpkg-query -W -f='${binary:Package} ${Priority}\n' 2>/dev/null | awk '$2=="required"||$2=="important"{print $1}') >/dev/null 2>&1
    say_ "  stored $(ls ./*.deb 2>/dev/null | wc -l | tr -d ' ') packages"
  fi
  ls ./*.deb >/dev/null 2>&1 || PART=1
  cd / 2>/dev/null
fi
have apt-get && [ ! -d "$P/debs" ] && PART=1

say_ "[2/4] Disk layout and boot files (for a computer that won't start)"
RS=$(findmnt -no SOURCE / 2>/dev/null); PK=""; [ -n "$RS" ] && PK=$(lsblk -no PKNAME "$RS" 2>/dev/null | head -1)
if [ -n "$PK" ] && [ -b "/dev/$PK" ] && have sfdisk && T 60 sfdisk -d "/dev/$PK" >"$P/disk-layout.sfdisk" 2>/dev/null; then say_ "  disk layout of /dev/$PK saved"
else rm -f "$P/disk-layout.sfdisk" 2>/dev/null; say_ "  disk layout: not saved (the system disk isn't a plain partitioned disk)"; fi
for b in /boot/firmware /boot/efi /boot; do
  if mountpoint -q "$b" 2>/dev/null || { [ "$b" = /boot ] && [ -d /boot ]; }; then
    out="$P/boot-$(printf '%s' "$b" | tr / _).tar.gz"
    if T 600 tar -C "$b" -czf "$out" . 2>/dev/null; then say_ "  boot files from $b saved ($(du -sh "$out" 2>/dev/null | cut -f1))"
    else rm -f "$out" 2>/dev/null; say_ "  WARNING: could not save the boot files from $b (stick full?)"; PART=1; fi
  fi
done
cp /etc/fstab "$P/" 2>/dev/null && say_ "  startup disk list (fstab) saved"
dpkg --get-selections >"$P/package-list.txt" 2>/dev/null
# a known-good copy of the sudo settings: Scan & Fix restores it if they ever break (only if valid right now)
if [ -f /etc/sudoers ] && have visudo && T 30 visudo -c >/dev/null 2>&1; then
  rm -rf "$P/sudoers.d" 2>/dev/null; mkdir -p "$P/sudoers.d" 2>/dev/null
  cp -p /etc/sudoers "$P/sudoers" 2>/dev/null && cp -p /etc/sudoers.d/* "$P/sudoers.d/" 2>/dev/null
  chmod 0700 "$P/sudoers.d" 2>/dev/null; say_ "  sudo settings saved (they are valid now)"
fi

say_ "[3/4] Repair data for personal files and settings (Protect)"
for d in /etc $(getent passwd 2>/dev/null | awk -F: '$3>=500 && $3<60000 && $6 ~ /^\/home/ {print $6}'); do
  [ -d "$d" ] || continue
  sz=$(du -sm "$d" 2>/dev/null | cut -f1)
  case "$sz" in ''|*[!0-9]*) sz=0;; esac
  if [ "$sz" -lt 4000 ]; then
    r=$(T 3600 bash "$STICK/ScanAndFix/protect-heal.sh" protect "$d" 2>/dev/null | tail -1)
    say_ "  $(printf '%s' "$d" | sed 's#^/home/[^/]*#a home folder#'): ${r:-could not be protected (stick full?)}"
  else say_ "  $(printf '%s' "$d" | sed 's#^/home/[^/]*#a home folder#') is ${sz} MB: too big to protect automatically (use Protect on its important folders)"; fi
done

say_ "[4/4] Virus definitions and reference files"
if have python3; then T 600 python3 "$STICK/ScanAndFix/canary.py" "$STICK" 2>/dev/null
else say_ "  reference files: skipped (python3 is missing on this computer)"; fi
FC=$(command -v freshclam 2>/dev/null || echo "$STICK/Tools/Linux/clamav-$(uname -m 2>/dev/null)/bin/freshclam")
if [ ! -x "$FC" ]; then say_ "  skipped: no virus scanner for this computer on the stick"
elif [ -z "$NET" ]; then say_ "  skipped: needs the internet"
else
  mkdir -p "$STICK/Tools/clamav-db" 2>/dev/null
  CONF=$(mktemp 2>/dev/null)
  if [ -n "$CONF" ] && printf 'DatabaseDirectory %s\nDatabaseMirror database.clamav.net\n' "$STICK/Tools/clamav-db" >"$CONF" \
     && LD_LIBRARY_PATH="$(dirname "$FC")/../lib" T 1800 "$FC" --config-file="$CONF" --quiet 2>/dev/null; then say_ "  definitions up to date"
  else say_ "  WARNING: virus definitions could not be updated (the download failed); the ones on the stick are kept"; fi
  [ -n "$CONF" ] && rm -f "$CONF"
fi

# extra fingerprints on top of ClamAV's own (Apple XProtect rules on a Mac; MalwareBazaar with a free abuse.ch key)
python3 "$STICK/ScanAndFix/extra-sigs.py" --stick "$STICK" 2>/dev/null || true
date '+%F %T' >/var/lib/unbrick-prepared 2>/dev/null; date '+%F %T' >"$P/prepared-on.txt" 2>/dev/null
say_ ""; say_ "$([ -n "$PART" ] && echo "This computer is only PARTLY prepared (see the lines above; run this again to finish)." || echo "This computer is prepared.") Stored on the stick: $(du -sh "$P" 2>/dev/null | cut -f1)"
exit 0
