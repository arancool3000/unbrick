#!/usr/bin/env bash
# Real end-to-end test of apps-linux.sh in a throw-away Linux VM (run as root). It breaks things on purpose,
# runs the fixer, checks every fix, runs undo, checks everything is back, then cleans up after itself.
#   sudo bash vm-test-linux.sh /path/to/test-stick      (the stick folder holding ScanAndFix/fixers/apps)
# Needs: cups, cups-client, gtk-update-icon-cache, hicolor-icon-theme, python3. Never run this on a real computer.
set -u
ST=$1; APPS="$ST/ScanAndFix/fixers/apps"; PASS=0; FAIL=0
t() { if eval "$2"; then PASS=$((PASS+1)); echo "  pass: $1"; else FAIL=$((FAIL+1)); echo "  FAIL: $1"; fi; }
TU=apptest; TH=/home/$TU; export APPS_HOMES=$TH   # only the test user's profiles
cp -p /etc/environment /root/environment.before-apps-test

# ---- break things
id $TU >/dev/null 2>&1 || useradd -m -s /bin/bash $TU
python3 -I "$APPS/tests/make_samples.py" "$TH" --clean && chown -R $TU:$TU "$TH"
mkdir -p /etc/opt/chrome/policies/managed
echo '{"ExtensionInstallForcelist": ["abcdefghijklmnopabcdefghijklmnop;https://x.test/u.xml"], "HomepageLocation": "http://search.searchmarquis.test/"}' >/etc/opt/chrome/policies/managed/zz-sample.json
echo 'http_proxy="http://127.0.0.1:3999/"' >>/etc/environment
lpadmin -x unbrick-test 2>/dev/null; lpadmin -p unbrick-test -E -v socket://127.0.0.1:9 -m raw 2>/dev/null
echo "test page" | lp -d unbrick-test >/dev/null; sleep 4; cupsdisable unbrick-test
gtk-update-icon-cache -f -q /usr/share/icons/hicolor
printf 'BROKEN' | dd of=/usr/share/icons/hicolor/icon-theme.cache bs=1 seek=8 conv=notrunc 2>/dev/null
timedatectl set-ntp false
WAIT=$(systemctl is-enabled systemd-networkd-wait-online.service 2>/dev/null)

# ---- scan changes nothing
before=$(md5sum /etc/environment /usr/share/icons/hicolor/icon-theme.cache | md5sum)
OUT=$(APPS_STUCK_MIN=0 bash "$APPS/apps-linux.sh" scan --no-report 2>&1); echo "$OUT" | sed 's/^/    /'
t "scan finds the Chrome hijack" 'echo "$OUT" | grep -q "FOUND browsers: Chrome (profile \"Default\"): search engine"'
t "scan finds the policy file" 'echo "$OUT" | grep -q "FOUND browsers: Chromium-family policy file zz-sample.json"'
t "scan finds the dead proxy" 'echo "$OUT" | grep -q "FOUND proxy"'
t "scan finds stuck print jobs" 'echo "$OUT" | grep -q "FOUND printers: .*stuck"'
t "scan finds the paused printer" 'echo "$OUT" | grep -q "FOUND printers: .*paused"'
t "scan finds the damaged icon cache" 'echo "$OUT" | grep -q "FOUND icons"'
t "scan mentions automatic time off, and leaves it" 'echo "$OUT" | grep -q "OK clock: .*was left off"'
t "scan changed nothing" '[ "$before" = "$(md5sum /etc/environment /usr/share/icons/hicolor/icon-theme.cache | md5sum)" ] && [ -f /etc/opt/chrome/policies/managed/zz-sample.json ]'
t "no traceback, no user name in output" '! echo "$OUT" | grep -qiE "traceback|$TU"'

# ---- fix
OUT=$(APPS_STUCK_MIN=0 APPS_SLOW_BOOT=0 APPS_SLOW_UNIT=0 bash "$APPS/apps-linux.sh" auto --no-report 2>&1); echo "$OUT" | sed 's/^/    /'
RUN=$(echo "$OUT" | sed -n 's/.* undo \(linux-[0-9-]*\)$/\1/p')
t "fix ran and printed an undo command" '[ -n "$RUN" ]'
t "Chrome reset, bookmarks kept" '[ ! -e "$TH/.config/google-chrome/Default/Preferences" ] && [ -f "$TH/.config/google-chrome/Default/Bookmarks" ]'
t "Firefox reset, passwords kept" '[ ! -e "$TH/.mozilla/firefox/x1y2z3.default-release/user.js" ] && [ -f "$TH/.mozilla/firefox/x1y2z3.default-release/logins.json" ]'
t "clean profiles untouched" '[ -f "$TH/.config/microsoft-edge/Default/Preferences" ] && [ -f "$TH/.mozilla/firefox/a9b8c7.clean/prefs.js" ]'
t "policy file moved" '[ ! -e /etc/opt/chrome/policies/managed/zz-sample.json ]'
t "proxy line switched off" 'grep -q "^# switched off by Unbrick: http_proxy" /etc/environment'
t "print queue empty and printer resumed" '[ -z "$(lpstat -o unbrick-test 2>/dev/null)" ] && lpstat -p unbrick-test | grep -qv disabled'
t "icon cache valid again" 'gtk-update-icon-cache --validate /usr/share/icons/hicolor'
t "automatic time still off (the clock is right)" '[ "$(timedatectl show -p NTP --value)" = no ]'
t "restore log has no user name" '! grep -q "$TU" "$ST/Quarantine/apps/$RUN/restore.log"'
t "second run finds nothing to fix" 'APPS_STUCK_MIN=0 bash "$APPS/apps-linux.sh" scan --no-report --only browsers,proxy,printers,iconcache,clock 2>&1 | grep -c " FOUND " | grep -qx 0'

# ---- undo
OUT=$(bash "$APPS/apps-linux.sh" undo "$RUN" 2>&1); echo "$OUT" | sed 's/^/    /'
t "undo reports success" 'echo "$OUT" | grep -q "FIXED undo: run $RUN put back"'
t "Chrome settings back, owned by the user" '[ -f "$TH/.config/google-chrome/Default/Preferences" ] && [ "$(stat -c %U "$TH/.config/google-chrome/Default/Preferences")" = $TU ]'
t "Firefox user.js and extensions back" '[ -f "$TH/.mozilla/firefox/x1y2z3.default-release/user.js" ] && [ -f "$TH/.mozilla/firefox/x1y2z3.default-release/extensions/fastfind@sample.xpi" ]'
t "policy file back" '[ -f /etc/opt/chrome/policies/managed/zz-sample.json ]'
t "proxy line back" 'grep -q "^http_proxy=" /etc/environment'
t "printer paused again and job re-queued" 'lpstat -p unbrick-test | grep -q disabled && [ -n "$(lpstat -o unbrick-test)" ]'
t "automatic time still off" '[ "$(timedatectl show -p NTP --value)" = no ]'
t "wait-online back as it was" '[ "$(systemctl is-enabled systemd-networkd-wait-online.service 2>/dev/null)" = "$WAIT" ]'
t "second undo is refused politely" 'bash "$APPS/apps-linux.sh" undo "$RUN" 2>&1 | grep -q "already undone"'

# ---- clean up the test damage
cancel -a unbrick-test 2>/dev/null; lpadmin -x unbrick-test
rm -f /etc/opt/chrome/policies/managed/zz-sample.json; cp -p /root/environment.before-apps-test /etc/environment
gtk-update-icon-cache -f -q /usr/share/icons/hicolor; timedatectl set-ntp true
userdel -r $TU 2>/dev/null
echo "RESULT: $PASS passed, $FAIL failed"
[ $FAIL -eq 0 ]
