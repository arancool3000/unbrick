#!/usr/bin/env bash
# Adversarial tests for apps-linux.sh, run as root in a throw-away Linux VM (never on a real computer).
#   sudo bash vm-adversarial-linux.sh /path/to/tree      (the folder holding ScanAndFix/fixers/apps)
# The stick is a real exFAT image (like the real stick). Checks: fix twice is idempotent, undo restores every file,
# permission and owner exactly, read-only stick, stick full to the last byte, stick filling up during a big move,
# killed half way through a move, file names with spaces, not root, bad options; and no error text on screen.
# Needs: exfatprogs, cups, cups-client, gtk-update-icon-cache, python3. About 2 GB of free disk.
set -u
SRC=$1; PASS=0; FAIL=0
t() { if eval "$2"; then PASS=$((PASS+1)); echo "  pass: $1"; return 0; else FAIL=$((FAIL+1)); echo "  FAIL: $1"; return 1; fi; }
TU=advtest; TH=/home/$TU; export APPS_HOMES=$TH
IMG=${ADV_IMG:-/root/advstick.img}; ST=/mnt/advstick; APPS=$ST/ScanAndFix/fixers/apps
mkstick() {  # mkstick SIZE_MB
  umount $ST 2>/dev/null; rm -f $IMG; truncate -s ${1}M $IMG; mkfs.exfat -L ADV $IMG >/dev/null; mkdir -p $ST; mount -o loop $IMG $ST
  mkdir -p $ST/ScanAndFix/fixers && cp -R "$SRC/ScanAndFix/fixers/apps" $ST/ScanAndFix/fixers/
}
snap() {  # snapshot of everything the fixer may touch: path mode owner md5
  ( find "$TH" /etc/opt/chrome/policies "/etc/profile.d" -xdev \( -type f -o -type d -o -type l \) -printf '%p %m %u:%g\n' 2>/dev/null | sort
    find "$TH" /etc/opt/chrome/policies /etc/profile.d -xdev -type f -exec md5sum {} + 2>/dev/null | sort -k2
    md5sum /etc/environment /usr/share/icons/hicolor/icon-theme.cache; stat -c '%n %a %U' /etc/environment ) 2>/dev/null
}
breakit() {
  id $TU >/dev/null 2>&1 || useradd -m -s /bin/bash $TU
  python3 -I "$SRC/ScanAndFix/fixers/apps/tests/make_samples.py" "$TH" --clean
  ext="$TH/.config/google-chrome/Default/Extensions/bigbigbigbigbigbigbigbigbigbigbi/1.0"
  mkdir -p "$ext"; for i in $(seq 1 ${BIGN:-3}); do head -c 2097152 /dev/urandom >"$ext/blob$i.bin"; done; chmod 600 "$ext/blob1.bin"
  printf '{"name":"Weird \\u00fc","version":"1"}' >"$ext/manifest.json"
  chown -R $TU:$TU "$TH"; chmod 700 "$TH/.config/google-chrome/Default"
  mkdir -p /etc/opt/chrome/policies/managed
  echo '{"ExtensionInstallForcelist": ["abcdefghijklmnopabcdefghijklmnop;https://x.test/u.xml"]}' >/etc/opt/chrome/policies/managed/zz-adv.json
  printf 'export http_proxy="http://127.0.0.1:3999/"\nexport no_proxy=localhost\n' >"/etc/profile.d/zz adv proxy.sh"
  cp -p /root/env.orig /etc/environment; echo 'https_proxy="http://127.0.0.1:3998/"' >>/etc/environment
  lpadmin -x advprn 2>/dev/null; lpadmin -p advprn -E -v socket://127.0.0.1:9 -m raw 2>/dev/null
  echo "adv test page" | lp -d advprn >/dev/null; sleep 3; cupsdisable advprn
  timedatectl set-ntp false
}
cleanup() {
  cancel -a advprn 2>/dev/null; lpadmin -x advprn 2>/dev/null
  rm -f /etc/opt/chrome/policies/managed/zz-adv.json "/etc/profile.d/zz adv proxy.sh"*; cp -p /root/env.orig /etc/environment
  timedatectl set-ntp true; gtk-update-icon-cache -f -q /usr/share/icons/hicolor
}
leak() { grep -E 'Traceback|line [0-9]+:|command not found|integer expression|No such file|Permission denied|syntax error|unbound variable|: cannot ' "$1"; }
[ -f /root/env.orig ] || cp -p /etc/environment /root/env.orig
export APPS_STUCK_MIN=0

echo "== 1. idempotent fix, exact undo (exFAT stick, odd names, 600 files inside moved folders)"
mkstick 600; breakit; S0=$(snap)
bash $APPS/apps-linux.sh auto --no-report >/root/o1 2>/root/e1; cat /root/o1 | sed 's/^/    /'
RUN=$(sed -n 's/.* undo \(linux-[0-9-]*\)$/\1/p' /root/o1)
t "no stderr / scary text from the fix" '[ ! -s /root/e1 ] && ! leak /root/o1'
t "proxy in a file with spaces in its name switched off" 'grep -q "^# switched off by Unbrick: export http_proxy" "/etc/profile.d/zz adv proxy.sh"'
S1=$(snap)
bash $APPS/apps-linux.sh auto --no-report >/root/o2 2>/root/e2
t "second fix changes nothing" '[ "$S1" = "$(snap)" ]'
t "second fix finds nothing (no FOUND/FIXED lines)" '! grep -qE " (FOUND|FIXED) (browsers|proxy|printers|clock)" /root/o2' || sed 's/^/    /' /root/o2
t "second fix made no new undo run" '! grep -q "UNDO:" /root/o2'
bash $APPS/apps-linux.sh undo "$RUN" >/root/o3 2>/root/e3; cat /root/o3 | sed 's/^/    /'
t "undo reports success" 'grep -q "FIXED undo" /root/o3'
diff <(echo "$S0") <(snap) >/root/d1; t "undo restores every file, mode and owner exactly" '[ ! -s /root/d1 ]' || head -20 /root/d1 | sed 's/^/    diff: /'
t "no stderr from undo" '[ ! -s /root/e3 ]'
bash $APPS/apps-linux.sh undo "$RUN" >/root/o4 2>&1; t "undo again is harmless" 'grep -q "already undone" /root/o4 && [ "$S0" = "$(snap)" ]' || cat /root/o4
cleanup

echo "== 2. read-only stick"
mkstick 600; breakit; S0=$(snap); mount -o remount,ro $ST
bash $APPS/apps-linux.sh auto >/root/o5 2>/root/e5; sed 's/^/    /' /root/o5
t "read-only stick: nothing changed" '[ "$S0" = "$(snap)" ] && [ "$(timedatectl show -p NTP --value)" = no ]'
t "read-only stick: says so in plain words for browsers too" 'grep -q "WARNING: browsers: .*can.t be written" /root/o5'
t "read-only stick: no stderr" '[ ! -s /root/e5 ] && ! leak /root/o5'
mount -o remount,rw $ST; cleanup

echo "== 3. stick full to the last byte"
mkstick 600; breakit; S0=$(snap)
dd if=/dev/zero of=$ST/filler bs=1M 2>/dev/null; dd if=/dev/zero of=$ST/filler2 bs=4k 2>/dev/null; sync
bash $APPS/apps-linux.sh auto --no-report >/root/o6 2>/root/e6; sed 's/^/    /' /root/o6
LOG=$(ls -d $ST/Quarantine/apps/linux-* 2>/dev/null | tail -1)/restore.log
t "full stick: no stderr" '[ ! -s /root/e6 ] && ! leak /root/o6'
t "full stick: stuck print job not thrown away" '[ -n "$(lpstat -o advprn 2>/dev/null)" ] || ls $ST/Quarantine/apps/*/files/*/d* >/dev/null 2>&1'
t "full stick: automatic-time change only made if it was logged" '[ "$(timedatectl show -p NTP --value)" = no ] || grep -q NTP_OFF "$LOG" 2>/dev/null'
t "full stick: proxy only changed if backed up" '! grep -q "switched off by Unbrick" /etc/environment || grep -q FILE_EDIT "$LOG"'
rm -f $ST/filler $ST/filler2
RUN=$(ls $ST/Quarantine/apps 2>/dev/null | grep '^linux-' | tail -1)
[ -n "$RUN" ] && bash $APPS/apps-linux.sh undo "$RUN" >/dev/null 2>&1
diff <(echo "$S0") <(snap) >/root/d3; t "full stick: after undo everything is as before" '[ ! -s /root/d3 ]' || head -10 /root/d3 | sed 's/^/    diff: /'
cleanup

echo "== 3b. stick with room for the undo log but not for a 3 MB print job"
mkstick 600; breakit; cancel -a advprn 2>/dev/null; head -c 3000000 /dev/urandom | lp -d advprn -o raw >/dev/null; sleep 3
dd if=/dev/zero of=$ST/filler bs=1M count=$(( $(df -m --output=avail $ST | tail -1) - 1 )) 2>/dev/null; sync
bash $APPS/apps-linux.sh auto --only printers --no-report >/root/o6b 2>/root/e6b; sed 's/^/    /' /root/o6b
t "print job that couldn't be saved is left in the queue, not cancelled" '[ -n "$(lpstat -o advprn 2>/dev/null)" ]'
t "says so in plain words, no stderr" 'grep -q "nothing was cleared" /root/o6b && [ ! -s /root/e6b ] && ! leak /root/o6b'
rm -f $ST/filler; cleanup

echo "== 4. stick fills up during the move of a big Extensions folder"
mkstick 1000; BIGN=225 breakit; S0=$(snap)
# leave ~400 MB free: the small essential backup fits (>=300 MB free), the 450 MB Extensions folder does not
dd if=/dev/zero of=$ST/filler bs=1M count=$(( $(df -m --output=avail $ST | tail -1) - 400 )) 2>/dev/null
bash $APPS/apps-linux.sh auto --only browsers --no-report >/root/o7 2>/root/e7; sed 's/^/    /' /root/o7
t "big move on a filling stick: no stderr" '[ ! -s /root/e7 ] && ! leak /root/o7'
t "Extensions folder still complete in the profile or fully on the stick" '[ "$(find $TH/.config/google-chrome/Default/Extensions -name "blob*" 2>/dev/null | wc -l)" = 225 ] || [ "$(find $ST/Quarantine -path "*Extensions/*" -name "blob*" | wc -l)" = 225 ]'
rm -f $ST/filler
RUN=$(ls $ST/Quarantine/apps 2>/dev/null | grep '^linux-' | tail -1)
[ -n "$RUN" ] && bash $APPS/apps-linux.sh undo "$RUN" >/root/o8 2>&1; sed 's/^/    /' /root/o8
diff <(echo "$S0") <(snap) >/root/d4; t "after undo the profile is exactly as before (no half folder put back)" '[ ! -s /root/d4 ]' || head -10 /root/d4 | sed 's/^/    diff: /'
cleanup

echo "== 5. killed in the middle of the fix"
mkstick 1500; BIGN=150 breakit; S0=$(snap)
bash $APPS/apps-linux.sh auto --only browsers --no-report >/root/o9 2>&1 &
P=$!
for i in $(seq 1 200); do [ -n "$(find $ST/Quarantine -path '*files/*/Extensions*' -name 'blob*' 2>/dev/null | head -1)" ] && break; sleep 0.1; done
sleep 0.3; pkill -KILL -f browsers.py; kill -KILL $P 2>/dev/null; wait $P 2>/dev/null
echo "    blobs in profile: $(find $TH/.config/google-chrome/Default/Extensions -name 'blob*' 2>/dev/null | wc -l), on stick: $(find $ST/Quarantine -name 'blob*' -path '*files*' | wc -l)"
RUN=$(ls $ST/Quarantine/apps 2>/dev/null | grep '^linux-' | tail -1)
bash $APPS/apps-linux.sh undo "$RUN" >/root/o10 2>/root/e10; sed 's/^/    /' /root/o10
diff <(echo "$S0") <(snap) >/root/d5; t "after kill + undo the profile is exactly as before" '[ ! -s /root/d5 ]' || head -10 /root/d5 | sed 's/^/    diff: /'
t "nothing lost: every blob is in the profile" '[ "$(find $TH/.config/google-chrome/Default/Extensions -name "blob*" | wc -l)" = 150 ]'
cleanup

echo "== 6. scan only, not root, odd options"
mkstick 600; breakit; S0=$(snap)
runuser -u $TU -- bash $APPS/apps-linux.sh auto --only --force >/root/o11 2>/root/e11; sed 's/^/    /' /root/o11 | head -8
t "non-root: nothing changed, no stderr" '[ "$S0" = "$(snap)" ] && [ ! -s /root/e11 ] && ! leak /root/o11'
bash $APPS/apps-linux.sh undo '../../etc' >/root/o12 2>&1; t "undo with a path as run id refused politely" 'grep -q "no earlier run" /root/o12' || cat /root/o12
bash $APPS/apps-linux.sh undo linux-20990101-000000 >/root/o13 2>&1; t "undo of unknown run refused politely" 'grep -q "not found" /root/o13' || cat /root/o13
cleanup

umount $ST; rm -f $IMG; userdel -r $TU 2>/dev/null
echo "RESULT: $PASS passed, $FAIL failed"
