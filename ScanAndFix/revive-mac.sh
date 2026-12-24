#!/bin/bash
# Revive a Mac stuck on the "support.apple.com/mac/startup" screen (Mac, run on a WORKING Mac).
# Uses Apple's own DFU revive / restore through Apple Configurator's command-line tool (cfgutil).
#   1. asks what kind of Mac is broken, shows the right cable port and the DFU key sequence;
#   2. waits until the broken Mac shows up in DFU mode;
#   3. runs REVIVE first (reinstalls the firmware and recoveryOS, keeps your files);
#   4. only if revive fails, offers RESTORE, which ERASES the Mac, and only after you type ERASE.
# It never restores by itself. Steps follow Apple's support articles "How to revive or restore Mac
# firmware" and "How to identify the DFU port on Mac".
#
# Usage:  revive-mac.sh            guided, interactive
#         revive-mac.sh --check    one line saying whether cfgutil is ready (exit 0 ready, 2 missing)
# Optional settings (for the app / tests):
#   RS_FAMILY=1..5   skip the "what kind of Mac" question     RS_WAIT_SECS=600  how long to wait for DFU
#   RS_CFGUTIL=path  use this cfgutil                          RS_POLL_SECS=3    how often to look
# Exit codes: 0 revived or restored, 1 stopped / not possible, 2 cfgutil missing, 3 no Mac found in DFU,
#             4 revive failed and restore not done, 5 restore failed.

DIR="$(cd "$(dirname "$0")" 2>/dev/null && pwd)"; STICK="$(dirname "$DIR")"
WAIT_SECS=${RS_WAIT_SECS:-600}; POLL=${RS_POLL_SECS:-3}
case "$WAIT_SECS" in ''|*[!0-9]*) WAIT_SECS=600;; esac          # ignore junk settings
case "$POLL" in ''|*[!0-9]*|0) POLL=3;; esac
TMP=$(mktemp -d "${TMPDIR:-/tmp}/revivemac.XXXXXX" 2>/dev/null) || { echo "Couldn't make a scratch folder. Free some disk space and try again."; exit 1; }
CHILD=""
cleanup() { [ -n "$CHILD" ] && kill "$CHILD" 2>/dev/null; rm -rf "$TMP" 2>/dev/null; }
trap cleanup EXIT
trap 'echo; echo "  Stopped. If a revive or restore was running, put the broken Mac back into DFU mode and run this again."; exit 1' INT TERM

say()  { printf '%s\n' "$*"; }
ask()  { # ask "question" -> answer in $REPLY ("" if there is no keyboard to ask)
  REPLY=""
  # the prompt is printed here, not with read -p: read -p writes to stderr, which is silenced
  if [ -z "$NOTTY" ] && { true </dev/tty; } 2>/dev/null; then printf '%s' "$1"
    read -r REPLY 2>/dev/null </dev/tty || { REPLY=""; NOTTY=1; echo; }   # Ctrl-D / closed keyboard: treat as no answer
  else NOTTY=1; say "$1(no keyboard available, skipping)"; fi
}
NOTTY=""; REPORT=""
note() { # keep a short, scrubbed record in Reports/ (no device IDs, no names)
  [ -z "$REPORT" ] && { mkdir -p "$STICK/Reports" 2>/dev/null && REPORT="$STICK/Reports/revive-mac_$(date +%F_%H%M%S).txt" || REPORT=/dev/null; }
  { printf '%s  %s\n' "$(date +%H:%M:%S)" "$*" >>"$REPORT"; } 2>/dev/null   # read-only stick: stay quiet
}

# ---------- 0. this must be a Mac ----------
if [ "$(uname -s)" != Darwin ]; then
  say "This needs a working Mac to rescue the broken one. Run it on a Mac (Apple's DFU tools only exist for macOS)."
  exit 1
fi

# ---------- 1. find cfgutil ----------
find_cfgutil() {
  CFG=""
  for c in "${RS_CFGUTIL:-}" "/Applications/Apple Configurator.app/Contents/MacOS/cfgutil" \
           "/Applications/Apple Configurator 2.app/Contents/MacOS/cfgutil" /usr/local/bin/cfgutil "$(command -v cfgutil 2>/dev/null)"; do
    [ -n "$c" ] && [ -x "$c" ] && { CFG="$c"; return 0; }
  done
  return 1
}
how_to_install() {
  cat <<'EOF'
  Apple Configurator isn't installed on this Mac, so the revive can't run from here yet.
  To install it (free, from Apple):
    1. Open the App Store, search for "Apple Configurator" (by Apple) and click Get.
    2. Open Apple Configurator once and accept its licence.
    3. Optional: in its menu bar choose Apple Configurator > Install Automation Tools...
       (that adds the cfgutil command; this script also finds it inside the app).
  Then run this again.
  No App Store? On a recent macOS, Finder can do the same job: once the broken Mac is in DFU mode
  a DFU window appears in Finder. Click "Revive Mac" first; only use "Restore Mac" if revive fails.
EOF
}

if [ "${1:-}" = "--check" ]; then
  if find_cfgutil; then say "Ready: Apple Configurator's cfgutil is installed."; exit 0
  else say "Apple Configurator isn't installed. Get it free from the Mac App Store, open it once, then try again."; exit 2; fi
fi

clear 2>/dev/null
cat <<'EOF'
  Revive a Mac stuck on "support.apple.com/mac/startup"
  ------------------------------------------------------
  That screen means the broken Mac's start-up firmware needs reinstalling. Apple's fix is to
  connect it to THIS (working) Mac with a USB-C cable and "revive" it in DFU mode.
  Revive keeps your files. Restore erases everything, and is only offered if revive fails.

  You need: this Mac on power and online, a USB-C cable that does data AND charging (Apple's
  USB-C Charge Cable is fine; NOT a Thunderbolt 3 cable), no hub in between, and about 60 GB free here.
EOF

if ! find_cfgutil; then
  echo; how_to_install; note "cfgutil not found"
  ans=""; ask "  Open the Apple Configurator page in the App Store now? (y/n): "; ans=$REPLY
  case "$ans" in y|Y|yes|YES) open "macappstore://apps.apple.com/app/apple-configurator/id1037126344" 2>/dev/null \
      || say "  Couldn't open the App Store. Open it yourself and search for Apple Configurator.";; esac
  exit 2
fi
note "cfgutil found"

# ---------- 2. which Mac is broken ----------
FAMILY=${RS_FAMILY:-}
case "$FAMILY" in 1|2|3|4|5) ;; *) FAMILY="";; esac   # a bad RS_FAMILY just means: ask
while [ -z "$FAMILY" ]; do
  cat <<'EOF'

  What kind of Mac is the BROKEN one?
    1  Laptop with Apple silicon (M1 or later): MacBook Air, MacBook Pro, MacBook Neo
    2  Desktop with Apple silicon: Mac mini, iMac, Mac Studio, Mac Pro
    3  Intel laptop with a T2 chip (MacBook Air 2018-2020, MacBook Pro 2018-2020)
    4  Intel desktop with a T2 chip (iMac Pro, Mac mini 2018, Mac Pro 2019, iMac 2020)
    5  Older Intel Mac, or not sure
  Hint: Macs from 2021 on are Apple silicon. If the screen shows "support.apple.com/mac/startup"
  with a "!" it is Apple silicon or T2. The model is on the box, the receipt, or under the case.
EOF
  ask "  Choose 1-5 (q to quit): "
  case "$REPLY" in 1|2|3|4|5) FAMILY=$REPLY;; q|Q) exit 1;; "") [ -n "$NOTTY" ] && { say "  Run this from a Terminal window so it can ask you questions."; exit 1; };; *) say "  Please type a number from 1 to 5.";; esac
done
note "family $FAMILY"

case "$FAMILY" in
  5) cat <<'EOF'

  Intel Macs without a T2 chip have no DFU mode, so this method can't help them.
  Instead, on the broken Mac:
    - Hold Option-Command-R while it starts: Internet Recovery downloads macOS from Apple and lets
      you reinstall it (Reinstall macOS keeps your files).
    - If you're not sure which Mac it is, start it while holding the power button. If you see
      "Loading startup options" it's Apple silicon: run this again and choose 1 or 2.
EOF
     exit 1;;
esac

# ---------- 3. port + DFU key sequence ----------
echo
say "  STEP 1: plug the cable into the right port"
case "$FAMILY" in
  1) cat <<'EOF'
    Facing the LEFT side of the broken laptop:
      - MacBook Pro 14-inch with M4, M5 or M6 (plain, not Pro or Max): the RIGHTMOST USB-C port
      - MacBook Air introduced 2025 or later: the RIGHTMOST USB-C port
      - every other Apple silicon MacBook Air / Pro, and MacBook Neo: the LEFTMOST USB-C port
    If it has MagSafe, power it through MagSafe. Unplug everything else from it.
EOF
  ;;
  2) cat <<'EOF'
    Facing the BACK of the broken Mac:
      - iMac and Mac Studio: the RIGHTMOST USB-C port
      - Mac mini introduced 2025 or later: the MIDDLE USB-C port on the back
      - older Apple silicon Mac mini: the LEFTMOST USB-C port
      - Mac Pro tower: on the top, the USB-C port FARTHEST from the power button
      - Mac Pro rack: on the front, the USB-C port CLOSEST to the power button
    Unplug everything else from it.
EOF
  ;;
  3) cat <<'EOF'
    Facing the LEFT side of the broken laptop: the RIGHTMOST USB-C port (nearest the front).
    Connect it to power too. Unplug everything else from it.
EOF
  ;;
  4) cat <<'EOF'
    Facing the BACK of the broken Mac:
      - iMac Pro / iMac 2020 and Mac mini 2018: the RIGHTMOST USB-C (Thunderbolt) port
      - Mac Pro 2019 tower: on the top, the USB-C port FARTHEST from the power button
      - Mac Pro 2019 rack: on the front, the USB-C port CLOSEST to the power button
    Unplug everything else from it.
EOF
  ;;
esac
say "    Plug the other end into this Mac directly (no hub or dock)."
echo
say "  STEP 2: put the broken Mac into DFU mode (its screen stays black; that's normal)"
case "$FAMILY" in
  1) cat <<'EOF'
    a. Connect both Macs to power.
    b. Hold the power (Touch ID) button up to 10 seconds until the broken Mac turns off.
       (If it turns on instead, do this again.)
    c. Press and release the power button, then IMMEDIATELY press and hold all four together:
         Left Control + Left Option + Right Shift + power button
    d. Keep holding all four for about 10 seconds, then let go of everything EXCEPT the power button.
    e. Keep holding the power button up to 10 more seconds, until this Mac notices it.
EOF
  ;;
  3) cat <<'EOF'
    a. Connect both Macs to power.
    b. Hold the power (Touch ID) button up to 10 seconds until the broken Mac turns off.
    c. Press and release the power button, then IMMEDIATELY press and hold all four together for about 3 seconds:
         Left Control + Left Option + Right Shift + power button
       then let go.
EOF
  ;;
  2|4) cat <<'EOF'
    a. Unplug the broken Mac from mains power (leave the USB-C cable in).
    b. Press and HOLD its power button.
    c. Still holding it, plug the power back in, and keep holding up to 10 seconds,
       until this Mac notices it.
EOF
  ;;
esac
say "    If this Mac asks to \"Allow accessory to connect\", let go and click Allow."
say "    If Finder opens a DFU window, you can close it: this script does the revive."
echo

# ---------- 4. wait for a Mac in DFU ----------
# cfgutil list prints one line per device, e.g. "Type: <model>  ECID: 0x...  ...". Phones and tablets are ignored.
cfg_list() {
  # no keyboard for it (it must never sit waiting on a hidden question), and give up after ~30 s if it hangs
  "$CFG" list </dev/null >"$TMP/list" 2>&1 &
  local p=$! n=0 rc
  while kill -0 "$p" 2>/dev/null && [ $n -lt 30 ]; do sleep 1; n=$((n + 1)); done
  kill "$p" 2>/dev/null; { wait "$p"; } 2>/dev/null; rc=$?
  grep -i 'ECID' "$TMP/list" 2>/dev/null \
    | grep -Eiv 'Type:[[:space:]]*(iPhone|iPad|iPod|AppleTV|Watch|AudioAccessory|RealityDevice|Vision)' >"$TMP/macs"
  NMACS=$(grep -c . "$TMP/macs" 2>/dev/null); NMACS=${NMACS:-0}
  if [ "$NMACS" = 0 ] && [ $rc -ne 0 ] && grep -Eiq 'licen[cs]e|agree|not permitted|denied|crash|abort' "$TMP/list"; then
    return 2   # cfgutil itself isn't working
  fi
  return 0
}
wait_for_dfu() {
  local waited=0 hinted=0 t0=$SECONDS
  say "  Waiting for the broken Mac to appear in DFU mode (up to $( [ "$WAIT_SECS" -ge 60 ] && echo "$((WAIT_SECS/60)) min" || echo "$WAIT_SECS s"), Ctrl-C to stop)..."
  while [ $waited -lt "$WAIT_SECS" ]; do
    cfg_list
    case $? in
      2) say "  Apple Configurator isn't finished setting up. Open Apple Configurator once, accept its licence, then run this again."
         note "cfgutil not usable"; return 2;;
    esac
    if [ "$NMACS" -gt 1 ]; then
      say "  More than one Apple device is in DFU or connected. Leave only the broken Mac plugged in; still looking..."
    elif [ "$NMACS" = 1 ]; then
      ECID=$(sed -nE 's/.*ECID:[[:space:]]*(0x[0-9A-Fa-f]+).*/\1/p' "$TMP/macs" | head -1)
      # model only, plain characters only (nothing odd from the device reaches the screen or the log)
      MTYPE=$(sed -nE 's/.*Type:[[:space:]]*([A-Za-z0-9,._-]{1,40}).*/\1/p' "$TMP/macs" | head -1)
      case "$ECID" in 0x*) say "  Found it${MTYPE:+ ($MTYPE)}."; note "device found${MTYPE:+ type $MTYPE}"; return 0;; esac
    fi
    if [ $hinted = 0 ] && [ $waited -ge 90 ]; then
      hinted=1
      cat <<'EOF'
  Not seen yet. Things to try:
    - Do the key sequence again; the timing matters.
    - Try the USB-C port on the OTHER side / end (Apple's port list has known exceptions).
    - Use a different USB-C cable that does data and charging (not Thunderbolt 3), with no hub.
    - Click Allow if this Mac asked about a new accessory.
EOF
    fi
    sleep "$POLL"; waited=$((SECONDS - t0))      # real time: looking can itself take up to 30 s
  done
  say "  No Mac showed up in DFU mode. Check the cable and port above, redo the key sequence, then run this again."
  note "timed out waiting for DFU"
  return 3
}

# ---------- 5. run cfgutil with a progress line; never show its raw output ----------
explain() { # one plain line from cfgutil's log
  local f="$TMP/run.log"
  if   grep -Eiq 'network|internet|offline|could not connect|NSURLError|timed out|server.*(unreachable|unavailable|error|fail)|(cannot|could not|unable to) reach' "$f"; then
    say "  Couldn't reach Apple's servers. Check this Mac is online; turn off any VPN or firewall that blocks Apple (17.0.0.0/8), then try again."
  elif grep -Eiq 'space|disk full|no room' "$f"; then
    say "  This Mac is short of disk space. Free about 60 GB, then try again."
  elif grep -Eiq 'disconnect|not found|no device|lost|unplug' "$f"; then
    say "  The broken Mac dropped off the cable. Check the cable and port, put it back into DFU mode, then try again."
  elif grep -Eiq 'requires a newer|too old|unsupported|software update' "$f"; then
    say "  This Mac's software is too old for the broken Mac. Update macOS and Apple Configurator here, then try again."
  else
    say "  Apple's tool reported a problem. Redo the DFU key sequence with a different cable or port, then try again."
  fi
}
run_cfg() { # run_cfg revive|restore  -> returns cfgutil's exit code
  : >"$TMP/run.log"
  if command -v caffeinate >/dev/null 2>&1; then   # keep this Mac awake while it works
    caffeinate -dims "$CFG" -e "$ECID" "$1" >"$TMP/run.log" 2>&1 &
  else
    "$CFG" -e "$ECID" "$1" >"$TMP/run.log" 2>&1 &
  fi
  CHILD=$!; local t=0
  while kill -0 "$CHILD" 2>/dev/null; do
    printf '\r  Working... %d min so far. Keep both Macs plugged in and this Mac awake.  ' $((t/60))
    sleep 5; t=$((t + 5))
  done
  wait "$CHILD"; local rc=$?; CHILD=""; echo
  # scrubbed copy for the report: no device IDs, serials, names, home folders or e-mail addresses
  { LC_ALL=C sed -E 's/0x[0-9A-Fa-f]{6,}/0x(id)/g; s/[0-9A-Fa-f]{8}-[0-9A-Fa-f]{16}/(id)/g; s/[0-9A-Fa-f]{25,}/(id)/g;
      s#/Users/[^/[:space:]]+#/Users/(you)#g; s/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+/(email)/g;
      s/([Nn]ame|NAME|[Ss]erial[Nn]umber|[Ss]erial|SERIAL)[:= ].*/\1: (hidden)/; s/[^[:print:]]//g' "$TMP/run.log" \
      | tail -n 20 | sed 's/^/      cfgutil: /' >>"${REPORT:-/dev/null}"; } 2>/dev/null
  return $rc
}

wait_for_dfu; rc=$?; [ $rc -ne 0 ] && exit $rc

echo
say "  STEP 3: revive (keeps your files)"
say "  This reinstalls the broken Mac's firmware and recovery system. It usually takes 5-30 minutes."
note "revive started"
if run_cfg revive; then
  note "revive succeeded"
  cat <<'EOF'

  Revive finished. The broken Mac should restart on its own.
  It may ask you to pick its startup disk and type a user's password; that's normal.
  If it still shows "support.apple.com/mac/startup", run this again: a restore may be needed.
EOF
  exit 0
fi
note "revive failed"
echo; say "  Revive didn't work."; explain

# ---------- 6. restore only if asked, with ERASE ----------
cat <<'EOF'

  The next option is RESTORE. It ERASES EVERYTHING on the broken Mac (all files, apps, accounts)
  and puts it back to factory settings. Only do this if the files are backed up or you can lose them.
  You can also stop now, fix the problem above, and try revive again: that keeps the files.
  After a restore an Apple silicon Mac asks for the Apple Account it was used with (Activation Lock);
  a T2 Mac starts macOS Recovery from the internet so you can install macOS.
EOF
# drop anything typed during the revive, so it can't answer the ERASE question
{ true </dev/tty; } 2>/dev/null && { while read -r -s -t 1 -n 1000 _ </dev/tty; do :; done; } 2>/dev/null
ask "  To ERASE the broken Mac and restore it, type ERASE (anything else stops): "
if [ "$REPLY" != ERASE ]; then
  say "  Nothing erased. Fix the problem above and run this again to retry revive (keeps files)."
  note "restore declined"; exit 4
fi
note "restore confirmed"

# the failed revive may have restarted it: make sure it's still (or again) in DFU
CONFIRMED=$ECID   # ERASE was typed for this Mac only
cfg_list
if [ "$NMACS" = 1 ] && grep -q "ECID:[[:space:]]*$CONFIRMED\([^0-9A-Fa-f]\|$\)" "$TMP/macs" 2>/dev/null; then :
else
  say "  The broken Mac left DFU mode. Do STEP 2 (the key sequence) again."
  wait_for_dfu; rc=$?; [ $rc -ne 0 ] && exit $rc
  if [ "$ECID" != "$CONFIRMED" ]; then
    say "  A different Mac is connected now, so nothing was erased. Run this again for that Mac."
    note "different device after confirm; restore not done"; exit 4
  fi
fi
echo
say "  Restoring. This downloads macOS (over 10 GB) and can take 30-90 minutes."
note "restore started"
if run_cfg restore; then
  note "restore succeeded"
  cat <<'EOF'

  Restore finished. The broken Mac restarts with a fresh macOS and walks you through setup.
  If it asks for the Apple Account it was used with, sign in with that account.
EOF
  exit 0
fi
note "restore failed"
echo; say "  Restore didn't work either."; explain
say "  If it keeps failing, it's likely a hardware fault: Apple or an Apple Authorised Service Provider can check it."
exit 5
