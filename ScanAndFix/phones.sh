#!/bin/bash
# Phones (from a Mac or Linux computer, phone plugged in by USB).
# Official methods only: Apple's recovery-mode restore and Android's own recovery / fastboot.
# This never bypasses Activation Lock or Google Factory Reset Protection: after an erase the phone
# still asks for its owner's Apple ID or Google account, which is what stops stolen phones being reused.
HERE="$(cd "$(dirname "$0")" && pwd)"
# every step below asks a question first; without a terminal (the app's window) the menu would repeat for ever
if ! { : </dev/tty; } 2>/dev/null; then
  echo "  This tool asks questions, so it needs a Terminal window. Open Terminal and run:"
  echo "    bash \"$HERE/phones.sh\""
  exit 1
fi
need() { command -v "$1" >/dev/null || { echo "  Needs $1 ($2)."; return 1; }; }

iphone() {
  echo; echo "iPhone / iPad"
  if command -v ideviceinfo >/dev/null && ideviceinfo -s >/dev/null 2>&1; then
    ideviceinfo -s | grep -E "DeviceName|ProductType|ProductVersion|SerialNumber" | sed 's/^/  /'
  else echo "  No iPhone detected in normal mode (or it's locked and hasn't trusted this computer)."; fi
  cat <<'EOF'

    1  Forgot the passcode: erase it and reinstall iOS   (official Apple restore)
    2  Stuck on the Apple logo or boot loop: reinstall iOS and KEEP data   (official "Update")
    3  Stuck in recovery mode: kick it back out
    b  Back
EOF
  read -r -p "  Choose: " c </dev/tty
  case $c in
    1|2)
      cat <<EOF
  First put the phone in recovery mode (it erases nothing on its own):
    iPhone 8 or later: press Volume Up, press Volume Down, then hold the Side button until the
                       computer-and-cable screen appears (keep holding past the Apple logo).
    iPhone 7:          hold Volume Down + Side together.
    iPhone 6s/SE (1st): hold Home + Side/Top together.
EOF
      if [ "$(uname -s)" = Darwin ]; then
        echo "  Then a Finder window offers Restore or Update. Choose $([ "$c" = 1 ] && echo "RESTORE (erases)" || echo "UPDATE (keeps data)")."
        open -a Finder; else
        need idevicerestore "apt install idevicerestore" && {
          if [ "$c" = 1 ]; then
            read -r -p "  This ERASES EVERYTHING on the phone, then reinstalls iOS. Type ERASE: " ok </dev/tty
            if [ "$ok" = ERASE ]; then idevicerestore -l -e || echo "  The restore didn't finish. Put the phone in recovery mode and try again."
            else echo "  Nothing was changed."; return; fi
          else idevicerestore -l || echo "  The update didn't finish. Put the phone in recovery mode and try again."; fi; }
      fi
      [ "$c" = 1 ] && echo "  After an erase it will ask for the owner's Apple ID (Activation Lock). That's expected."
      ;;
    3) need irecovery "brew install libirecovery / apt install libirecovery-1.0-utils" && irecovery -n && echo "  Told it to leave recovery mode.";;
  esac
}

android() {
  echo; echo "Android"
  need adb "Mac: brew install --cask android-platform-tools; Linux: apt install adb fastboot" || return
  adb devices | tail -n +2 | grep -v '^$' | sed 's/^/  adb: /'
  fastboot devices 2>/dev/null | sed 's/^/  fastboot: /'
  cat <<'EOF'

    1  Won't boot / boot loop after a change (an app, a wallpaper, an update)
    2  Forgot the PIN or pattern: factory reset from recovery
    3  Reinstall the official system (sideload an OTA file you downloaded from the maker)
    4  Show phone info and recent crash logs (needs USB debugging already on)
    b  Back
EOF
  read -r -p "  Choose: " c </dev/tty
  case $c in
    1)
      if adb get-state 2>/dev/null | grep -q device; then
        echo "  The phone answers over USB debugging. The gentle fixes clear its wallpaper and restart it in Safe Mode."
        read -r -p "  Do that now? Your apps, photos and messages stay. [y/N] " a </dev/tty; [[ $a =~ ^[yY] ]] || { echo "  Nothing was changed."; return; }
        echo "  - clearing the wallpaper (fixes the 2020 'bad wallpaper' boot loop):"
        adb shell cmd wallpaper clear 2>/dev/null || adb shell "su -c 'rm -f /data/system/users/0/wallpaper*'" 2>/dev/null || echo "    not allowed on this phone"
        echo "  - most recent crash:"; adb logcat -b crash -d 2>/dev/null | tail -15 | sed 's/^/    /'
        echo "  - restarting into Safe Mode (third-party apps off):"; adb shell setprop persist.sys.safemode 1 2>/dev/null; adb reboot
        echo "  If Safe Mode boots, uninstall the last app you added, then restart normally."
      else cat <<'EOF'
  No USB debugging, so use the phone's own tools:
  - Safe Mode: power off, power on, and hold Volume Down when the logo appears. If it boots,
    remove the last app or change the wallpaper, then restart.
  - Recovery: power off, hold Volume Down + Power (Pixel) or Volume Up + Power (Samsung, often
    with the cable plugged in). Choose "Wipe cache partition" if offered; it keeps your data.
  - If nothing else works, "Wipe data/factory reset" in recovery erases the phone (option 2).
EOF
      fi;;
    2) cat <<'EOF'
  In recovery mode (see option 1), choose "Wipe data/factory reset" with the volume keys and
  confirm with Power. Everything on the phone is erased. Afterwards it asks for the Google account
  that was on it (Factory Reset Protection). That's expected.
EOF
      if fastboot devices 2>/dev/null | grep -q .; then
        read -r -p "  The phone is in fastboot. Reboot it into recovery now? [y/N] " a </dev/tty; [[ $a =~ ^[yY] ]] && fastboot reboot recovery; fi;;
    3) read -r -p "  Path to the maker's OTA .zip: " z </dev/tty
       z="${z%"${z##*[![:space:]]}"}"; z="${z#[\"\']}"; z="${z%[\"\']}"   # a dragged-in path comes with quotes or a space
       [ -f "$z" ] || z=$(printf '%s' "$z" | sed 's/\\\(.\)/\1/g')          # the Mac Terminal writes a space as "\ "
       [ -f "$z" ] || { echo "  There's no file at that path. Nothing was sent."; return; }
       need python3 "it checks that the update is for your exact model" || return
       echo "  In recovery choose 'Apply update from ADB', then press Enter here."; read -r _ </dev/tty
       python3 "$HERE/phonereviver.py" sideload "$z" --confirm SIDELOAD;;   # checks it's a full, signed update for this model
    4) adb shell getprop | grep -E "ro.product.model|ro.build.version.release|ro.build.display.id" | sed 's/^/  /'
       adb logcat -b crash -d | tail -30 | sed 's/^/  /';;
  esac
}

while true; do
  echo; echo "  PHONES:  1 iPhone/iPad   2 Android   q Quit"
  read -r -p "  Choose: " p </dev/tty || exit 0
  case $p in 1) iphone;; 2) android;; q|Q) exit 0;; esac
done
