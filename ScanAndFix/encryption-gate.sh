#!/bin/bash
# Encrypted-disk check before a repair, for the Mac and Linux / Pi scan scripts (bash 3.2 compatible).
#
#   bash encryption-gate.sh <volume> <fs|boot|firmware|disk|read>
#        exit 0 = proceed, 10 = skip, 11 = unlocked. Last stdout line: the device to repair, or the reason to skip.
#   or, inside a script:
#        . "$STICK/ScanAndFix/encryption-gate.sh"
#        enc_gate "$dev" fs; case $? in 0|11) dev=$ENC_DEV;; *) say_ "  $ENC_REASON"; continue;; esac
#        ($ENC_NOTES: lines for the report.  enc_lock "$ENC_DEV" after the repair closes what was unlocked.)
#
# Uses encryption.py (prompts for the recovery key, unlocks, backs up LUKS headers) when this computer has Python 3.
# Without Python it does a plain check: it never unlocks anything, it only skips repairs on locked disks
# (and still saves the LUKS header first).
_ENC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)"

_enc_python() {
  local p
  p=$(command -v python3 2>/dev/null) || return 0
  # /usr/bin/python3 on a Mac is only a stub until Apple's developer tools are installed
  if [ "$(uname -s)" = Darwin ] && [ "$p" = /usr/bin/python3 ]; then xcode-select -p >/dev/null 2>&1 || return 0; fi
  printf '%s\n' "$p"
}

_enc_plain() {   # no Python: look, never unlock
  local v=$1 k=$2 t="" child="" stick d u fresh c notes=""
  case "$k" in read|scan|copy|image|backup) return 0;; esac
  if [ "$(uname -s)" = Darwin ]; then
    local pl; pl=$(diskutil info -plist "$v" 2>/dev/null)
    if printf '%s' "$pl" | grep -A1 '<key>Locked</key>' | grep -q '<true/>'; then
      ENC_REASON="$v is locked (encrypted), so the repair was skipped. Unlock it in Disk Utility, then run this again."
      return 10
    fi
    if [ -z "$pl" ] && [ "$k" != fs ]; then
      ENC_REASON="Unbrick couldn't check whether $v is encrypted, so the change wasn't made."; return 10
    fi
    return 0
  fi
  command -v blkid >/dev/null 2>&1 && t=$(blkid -p -o value -s TYPE "$v" 2>/dev/null)
  if [ "$k" != fs ] && ! { command -v blkid && command -v lsblk; } >/dev/null 2>&1; then   # can't look: only fsck, which refuses a locked disk itself, may go on
    ENC_REASON="Unbrick couldn't check whether $v is encrypted, so the change wasn't made."; return 10
  fi
  case "$t" in
    crypto_LUKS|BitLocker)
      if [ "${MODE:-ask}" = scan ] && [ "$k" != fs ]; then ENC_REASON="$v is encrypted; in scan-only mode nothing is changed."; return 10; fi
      child=$(lsblk -n -l -o NAME,TYPE "$v" 2>/dev/null | awk '$2=="crypt"{print $1; exit}')
      if [ "$t" = crypto_LUKS ] && [ "${MODE:-ask}" != scan ]; then
        stick="$(cd "$_ENC_DIR/.." && pwd)"; d="$stick/Backups/encryption"
        u=$(blkid -p -o value -s UUID "$v" 2>/dev/null | tr -cd 'A-Za-z0-9-')
        # one fresh copy per disk per day is enough (encryption.py does the same); a disk without an ID always gets
        # a fresh one, so another disk's copy is never taken for this one's
        fresh=""; [ -n "$u" ] || { u="nouuid-$(basename "$v" | tr -cd 'A-Za-z0-9')"; fresh=1; }
        if [ -z "$fresh" ] && ls "$d/luks-header-$u-$(date +%Y-%m-%d)"*.img >/dev/null 2>&1; then :
        elif ! { mkdir -p "$d" && cryptsetup luksHeaderBackup "$v" --header-backup-file "$d/luks-header-$u-$(date +%Y-%m-%d_%H%M%S)-$$.img"; } 2>/dev/null; then
          rm -f "$d/luks-header-$u-"*"-$$.img" 2>/dev/null   # half a copy (stick full) must not pass for a good one next time
          ENC_REASON="$v is encrypted (LUKS) and the safety copy of its encryption header couldn't be made, so nothing was changed."
          return 10
        fi
        chmod 600 "$d/luks-header-$u-"*.img 2>/dev/null   # (a FAT or exFAT stick can't, which is no reason to stop)
        ENC_NOTES="Safety copy of $v's encryption header saved to the stick (Backups/encryption)."
      fi
      case "$k" in boot|firmware|disk)
        if [ "$t" = BitLocker ]; then   # locked or open: a change from outside Windows can bring up the recovery key screen
          ENC_REASON="$v is encrypted with BitLocker, and this change could make Windows ask for the 48-digit recovery key, so it wasn't made. Find the key first (aka.ms/myrecoverykey), then make the change from Windows itself."
          return 10
        fi;;
      esac
      if [ "$t" = crypto_LUKS ] && { [ "$k" = firmware ] || [ "$k" = boot ]; }; then
        # a disk that unlocks with the security chip may ask for its passphrase after a firmware or boot change
        if cryptsetup luksDump "$v" 2>/dev/null | grep -q -i -E 'systemd-tpm2|clevis|tpm2'; then
          ENC_REASON="$v unlocks with the security chip (TPM), and after a $k change it may ask for its passphrase once. The change wasn't made: make sure you know the passphrase, then run this again."
          return 10
        fi
        return 0
      fi
      if [ -n "$child" ]; then [ "$k" = fs ] && ENC_DEV="/dev/mapper/$child"; return 0; fi
      ENC_REASON="$v is locked (encrypted), so the repair was skipped. Your files are untouched. Open the disk and type its password or key, then run this again."
      return 10;;
  esac
  # a whole disk: a start-up, firmware or layout change also concerns the encrypted partitions on it
  if [ "$k" != fs ]; then
    for c in $(lsblk -n -l -p -o NAME,TYPE,FSTYPE "$v" 2>/dev/null | awk '$1!=d && (tolower($3)=="crypto_luks" || tolower($3)=="bitlocker") {print $1}' d="$v"); do
      _enc_plain "$c" "$k" || { ENC_REASON="$v holds an encrypted partition ($c): $ENC_REASON"; ENC_DEV=$v; return 10; }
      [ -n "$ENC_NOTES" ] && notes="$notes${notes:+
}$ENC_NOTES"; ENC_NOTES=""
    done
    ENC_DEV=$v; ENC_NOTES=$notes
  fi
  return 0
}

enc_gate() {
  local v=$1 k=${2:-disk} out rc py last
  ENC_DEV=$v; ENC_REASON=""; ENC_NOTES=""
  py=$(_enc_python)
  if [ -n "$py" ] && [ -f "$_ENC_DIR/encryption.py" ]; then
    out=$("$py" -I "$_ENC_DIR/encryption.py" gate "$v" "$k" --mode "${MODE:-ask}"); rc=$?
    case $rc in
      0|10|11) ;;
      *) rc=10; out="Unbrick couldn't check whether $v is encrypted, so the repair was skipped to be safe.";;
    esac
    last=$(printf '%s\n' "$out" | tail -n 1)
    ENC_NOTES=$(printf '%s\n' "$out" | sed '$d')
    if [ $rc = 10 ]; then ENC_REASON=$last; elif [ -n "$last" ]; then ENC_DEV=$last; fi
    return $rc
  fi
  _enc_plain "$v" "$k"
}

enc_lock() {   # close what enc_gate unlocked (only Unbrick's own unlocks)
  local py; py=$(_enc_python)
  [ -n "$py" ] && "$py" -I "$_ENC_DIR/encryption.py" lock "$1" >/dev/null 2>&1
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  if [ $# -lt 2 ]; then echo "usage: encryption-gate.sh <volume> <fs|boot|firmware|disk|read>"; exit 1; fi
  enc_gate "$1" "$2"; rc=$?
  [ -n "$ENC_NOTES" ] && printf '%s\n' "$ENC_NOTES"
  if [ $rc = 10 ]; then printf '%s\n' "$ENC_REASON"; else printf '%s\n' "$ENC_DEV"; fi
  exit $rc
fi
