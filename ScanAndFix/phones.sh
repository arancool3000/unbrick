#!/bin/bash
# Phones (from a Mac or Linux computer, phone plugged in by USB).
# Official methods only: Apple's recovery-mode restore and Android's own recovery / fastboot.
# This never bypasses Activation Lock or Google Factory Reset Protection: after an erase the phone
# still asks for its owner's Apple ID or Google account, which is what stops stolen phones being reused.
# In a Terminal: a menu, one question at a time. From the app (nobody can answer there): it looks at the phone
# that is plugged in, changes nothing, and says the best next step.
HERE="$(cd "$(dirname "$0")" && pwd)"; STICK="${UNBRICK_STICK:-$(dirname "$HERE")}"; OS=$(uname -s)
# on a Mac without Apple's developer tools, python3 is a stand-in that only opens an install window
have_py() { local p; p=$(command -v python3) || return 1; [ "$OS" != Darwin ] || [ "$p" != /usr/bin/python3 ] || xcode-select -p >/dev/null 2>&1; }
# Google's phone tools that came with the stick (the Linux ones are for ordinary PCs, not a Raspberry Pi)
case "$OS $(uname -m)" in Darwin*) T="$STICK/Tools/Mac/platform-tools";; *x86_64) T="$STICK/Tools/Linux/platform-tools";; *) T="";; esac
[ -n "$T" ] && [ -x "$T/adb" ] && PATH="$PATH:$T"

BUTTONS='    iPhone 8 or later: press Volume Up, press Volume Down, then hold the Side button until a
                       cable and a computer show (keep holding past the Apple logo).
    iPhone 7:          hold Volume Down + Side together.
    Older, and iPads with a Home button: hold Home + the top or side button together.'

look() {   # no Terminal: look only, whatever button started it
  if have_py; then MODE=scan exec python3 "$HERE/phonereviver.py"; fi
  echo "  Looking for a phone on the USB ports..."
  local u=""; if [ "$OS" = Darwin ]; then u=$(ioreg -p IOUSB -l -w0 2>/dev/null); else u=$(cat /sys/bus/usb/devices/*/product 2>/dev/null); fi
  if printf '%s' "$u" | grep -qE 'iPhone|iPad|Apple Mobile Device'; then
    echo "  Found an iPhone or iPad. If it doesn't start, put it in recovery mode (this erases nothing by itself):"; echo "$BUTTONS"
    local how="open Finder, click it in the list on the left"; [ "$OS" = Darwin ] || how="use a Mac, or the Apple Devices app on a Windows PC,"
    echo "Next step: with the phone in recovery mode, $how and choose Update. It keeps your data. Restore erases everything."
  else
    echo "  No iPhone found. Android phones can't be checked from here, because this computer has no Python (free, from python.org)."
    echo "Next step: try another USB cable (many only charge) and unlock the phone. An Android phone that won't start: see 'Phone boot-loop rescue'."
  fi
  exit 0
}
# a Terminal needs both: a screen to write to and a person to read from (the app's own programs can only write)
{ [ -t 1 ] && { : </dev/tty; } 2>/dev/null; } || look

iphone() {
  echo; echo "iPhone / iPad"
  if command -v ideviceinfo >/dev/null && ideviceinfo -s >/dev/null 2>&1; then
    ideviceinfo -s | grep -E "DeviceName|ProductType|ProductVersion" | sed 's/^/  /'
  else echo "  No iPhone answered in normal mode. That's fine: the steps below work for one that won't start."; fi
  cat <<'EOT'

    1  Stuck on the Apple logo or restarting: reinstall iOS and KEEP your data   (try this first)
    2  Forgot the passcode: ERASE it and reinstall iOS   (Apple's only official way)
    3  Stuck on the cable-and-computer screen: leave recovery mode
    b  Back
EOT
  read -r -p "  Choose: " c </dev/tty
  case $c in
    1|2)
      echo "  First put the phone in recovery mode (it erases nothing on its own):"; echo "$BUTTONS"
      if [ "$OS" = Darwin ]; then
        local pick="UPDATE (keeps your data)"; [ "$c" = 2 ] && pick="RESTORE (erases everything)"
        echo "  Then a Finder window offers Restore or Update. Choose $pick."
        open -a Finder
      else
        have_py || { echo "  This needs Python (sudo apt install python3)."; return; }
        if [ "$c" = 2 ]; then
          read -r -p "  This ERASES EVERYTHING on the phone, then reinstalls iOS. Type ERASE: " ok </dev/tty
          [ "$ok" = ERASE ] || { echo "  Nothing was changed."; return; }
          MODE=auto python3 "$HERE/iosrestore.py" erase --confirm ERASE
        else read -r -p "  Press Enter when the phone shows the cable and computer. " _ </dev/tty; MODE=auto python3 "$HERE/iosrestore.py" update; fi
      fi
      [ "$c" = 2 ] && echo "  After an erase it asks for the owner's Apple Account (Activation Lock). That's expected."
      ;;
    3) if command -v irecovery >/dev/null; then irecovery -n && echo "  Told it to leave recovery mode."
       else echo "  iPhone 8 or later: press Volume Up, press Volume Down, then hold the Side button until the Apple logo shows, and let go."
            echo "  iPhone 7: hold Volume Down + Side instead. Older, and iPads with a Home button: Home + the top or side button."; fi;;
  esac
}

no_python_steps() {
  cat <<'EOT'
  Use the phone's own tools:
  - Safe Mode: power off, power on, and hold Volume Down when the logo appears. If it starts,
    remove the last app or change the wallpaper, then restart.
  - Recovery: power off, hold Volume Down + Power (Pixel) or Volume Up + Power (Samsung, often
    with the cable plugged in). Choose "Wipe cache partition" if offered; it keeps your data.
  - If nothing else works, "Wipe data/factory reset" in recovery erases the phone (option 2).
EOT
}

android() {
  echo; echo "Android"
  cat <<'EOT'

    1  Won't start, keeps restarting or keeps crashing: find out why
    2  Forgot the PIN or pattern: factory reset from recovery
    3  Reinstall the official system (an update file you downloaded from the phone's maker)
    4  The buttons and steps for your phone (Samsung, Pixel, OnePlus, Xiaomi, Motorola)
    b  Back
EOT
  read -r -p "  Choose: " c </dev/tty
  case $c in
    1)
      have_py || { no_python_steps; return; }
      MODE=scan python3 "$HERE/phonereviver.py"
      command -v adb >/dev/null && adb get-state 2>/dev/null | grep -q '^device' || return
      echo "  Fix copies the photos off the phone, then turns off an app that keeps crashing (if there is one). Nothing is erased."
      read -r -p "  Do that now? [y/N] " a </dev/tty; [[ $a =~ ^[yY] ]] || { echo "  Nothing was changed."; return; }
      MODE=auto python3 "$HERE/phonereviver.py";;
    2) cat <<'EOT'
  In recovery mode (option 4 has the buttons), choose "Wipe data/factory reset" with the volume keys and
  confirm with Power. EVERYTHING on the phone is erased. Afterwards it asks for the Google account
  that was on it (Factory Reset Protection). That's expected: check you know its password first.
EOT
      if fastboot devices 2>/dev/null | grep -q .; then
        read -r -p "  The phone is in fastboot. Reboot it into recovery now? [y/N] " a </dev/tty; [[ $a =~ ^[yY] ]] && fastboot reboot recovery; fi;;
    3) read -r -p "  Path to the maker's update file (.zip): " z </dev/tty
       z="${z%"${z##*[![:space:]]}"}"; z="${z#[\"\']}"; z="${z%[\"\']}"   # a dragged-in path comes with quotes or a space
       [ -f "$z" ] || z=$(printf '%s' "$z" | sed 's/\\\(.\)/\1/g')          # the Mac Terminal writes a space as "\ "
       [ -f "$z" ] || { echo "  There's no file at that path. Nothing was sent."; return; }
       have_py || { echo "  This needs Python, which checks that the update is for your exact model. It's free from python.org."; return; }
       echo "  In recovery choose 'Apply update from ADB', then press Enter here."; read -r _ </dev/tty
       python3 "$HERE/phonereviver.py" sideload "$z" --confirm SIDELOAD;;   # checks it's a full, signed update for this model
    4) if have_py && [ -f "$HERE/bootloop.py" ]; then python3 "$HERE/bootloop.py"; else no_python_steps; fi;;
  esac
}

# adb leaves a helper running. If this menu started it, it ends with the menu: otherwise the stick stays "in use"
command -v adb >/dev/null && ! (exec 3<>/dev/tcp/127.0.0.1/5037) 2>/dev/null && trap 'adb kill-server >/dev/null 2>&1' EXIT
while true; do
  echo; echo "  PHONES:  1 iPhone/iPad   2 Android   q Quit"
  read -r -p "  Choose: " p </dev/tty || exit 0
  case $p in 1) iphone;; 2) android;; q|Q) exit 0;; esac
done
