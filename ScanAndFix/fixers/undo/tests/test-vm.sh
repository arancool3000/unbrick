#!/bin/bash
# Real test on a Debian/Ubuntu machine or VM (as root): install an update, make a service fail because of it,
# let "undo.py auto" find and roll it back, then put it back with one "undo". Also tests the GRUB kernel switch
# with a temporary copy of the running kernel (nothing is restarted).
#   sudo bash tests/test-vm.sh [stick folder for the backups]
set -u
HERE="$(cd "$(dirname "$0")/.." && pwd)"
S="${1:-/var/tmp/undo-test-stick}"; mkdir -p "$S"
U="python3 $HERE/undo.py --stick $S"
pass=0; fail=0
ok() { if eval "$2"; then pass=$((pass + 1)); echo "  ok   $1"; else fail=$((fail + 1)); echo "  FAIL $1"; fi; }
ver() { dpkg-query -W -f='${Version}' "$1" 2>/dev/null; }
waitlock() { python3 -c 'import fcntl,os,time
for i in range(240):
    try:
        fd=os.open("/var/lib/dpkg/lock-frontend",os.O_RDWR); fcntl.lockf(fd,fcntl.LOCK_EX|fcntl.LOCK_NB); os.close(fd); break
    except OSError: time.sleep(5)'; }
apt_() { DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=900 -y -q "$@" >/tmp/undo-test-apt.log 2>&1; }

# This shared test VM keeps /var/cache/apt in a small RAM disk that apt can't fit in: give apt a roomier cache folder.
if [ "$(df -Pm /var/cache/apt 2>/dev/null | awk 'NR==2{print $2}')" -lt 300 ] 2>/dev/null; then
  mkdir -p /root/undo-test-aptcache/archives/partial
  printf 'Dir::Cache "/root/undo-test-aptcache/";\n' > /root/undo-test-apt.conf
  export APT_CONFIG=/root/undo-test-apt.conf
  echo "(apt cache moved to /root/undo-test-aptcache for this test)"
fi
# pick a small package that the archive offers in two versions
PKG=""; OLD=""; NEW=""
for p in jq nano less bc zip unzip bsdextrautils tree lsof file patch; do
  v=$(apt-cache madison "$p" 2>/dev/null | awk '{print $3}' | sort -u)
  [ "$(printf '%s\n' "$v" | grep -c .)" -ge 2 ] || continue
  n=$(apt-cache policy "$p" | awk '/Candidate:/{print $2}'); o=$(printf '%s\n' "$v" | grep -vxF "$n" | tail -1)
  # only a package whose older version installs on its own (no other package has to change with it)
  sim=$(apt-get -s install --allow-downgrades "$p=$o" 2>/dev/null) || continue
  [ "$(printf '%s\n' "$sim" | grep -c '^Inst ')" = 1 ] && ! printf '%s\n' "$sim" | grep -q '^Remv ' || continue
  PKG=$p; NEW=$n; OLD=$o; break
done
[ -n "$PKG" ] || { echo "no package with two versions found (no internet?)"; exit 2; }
echo "test package: $PKG  older $OLD  newer $NEW"

cleanup() {
  apt-mark unhold "$PKG" >/dev/null 2>&1
  systemctl disable --now undotest-app.service >/dev/null 2>&1
  rm -f /etc/systemd/system/undotest-app.service /usr/local/sbin/undotest-check; systemctl daemon-reload
  if [ -n "${FAKEK:-}" ]; then rm -rf "/boot/vmlinuz-$FAKEK" "/boot/initrd.img-$FAKEK" "/lib/modules/$FAKEK"; update-grub >/dev/null 2>&1; fi
}
trap cleanup EXIT

# --- 1. the "it worked yesterday" story
apt_ install --allow-downgrades "$PKG=$OLD"; ok "older $PKG installed" '[ "$(ver $PKG)" = "$OLD" ]'
sleep 3
printf '#!/bin/sh\n[ "$(dpkg-query -W -f="\\${Version}" %s)" = "%s" ]\n' "$PKG" "$OLD" > /usr/local/sbin/undotest-check; chmod 755 /usr/local/sbin/undotest-check
cat > /etc/systemd/system/undotest-app.service <<EOF
[Unit]
Description=Unbrick undo test (fails with the newer $PKG)
[Service]
Type=oneshot
ExecStart=/usr/local/sbin/undotest-check
EOF
systemctl daemon-reload
apt_ install "$PKG"; ok "update to $NEW installed" '[ "$(ver $PKG)" = "$NEW" ]'
sleep 61
systemctl start undotest-app.service 2>/dev/null; sleep 2; systemctl reset-failed undotest-app.service; systemctl start undotest-app.service 2>/dev/null
ok "the test service now fails" '! systemctl is-active -q undotest-app.service && journalctl -u undotest-app.service -n 20 | grep -q "Failed with result"'

out=$($U list 2>&1); echo "$out" | sed 's/^/    | /'
ok "list shows the update" 'echo "$out" | grep -q "updated $PKG"'
ok "summary blames the update" 'echo "$out" | grep -q "SUMMARY: Today at [0-9:]* Linux updated $PKG, and .*the service undotest-app started failing"'

DOWN_BEFORE=$(echo "$out" | grep -c "downgraded $PKG")
NFILES=$(dpkg-query -L "$PKG" | while read -r f; do [ -e "$f" ] && [ ! -d "$f" ] && echo x; done | wc -l)
waitlock
out=$($U auto 2>&1); echo "$out" | sed 's/^/    | /'
ok "auto rolled it back" '[ "$(ver $PKG)" = "$OLD" ] && echo "$out" | grep -qE "^  [0-9:]{8} FIXED rolled back $PKG"'
ok "update paused (held)" 'apt-mark showhold | grep -qx "$PKG"'
ok "service works again" 'echo "$out" | grep -q "FIXED undotest-app runs without errors again"'
ok "backup copy of the newer version kept on the stick" 'ls "$S"/Undo/last-change/linux-*/*/${PKG}_*.deb >/dev/null 2>&1'
deb=$(ls "$S"/Undo/last-change/linux-*/*/${PKG}_*.deb | head -1)
ok "backup is a valid package with every file" '[ "$(dpkg-deb -c "$deb" | grep -vc "/$")" -eq "$NFILES" ] && dpkg-deb -f "$deb" Version | grep -qxF "$NEW"'
ok "no traceback" '! echo "$out" | grep -q Traceback'

out=$($U auto 2>&1)
ok "second pass: nothing rolled back twice" 'echo "$out" | grep -q "already rolled back" && ! echo "$out" | grep -q "FIXED rolled back"'
ok "our own downgrade is not listed as a change" '[ "$(echo "$out" | grep -c "downgraded $PKG")" -le "$DOWN_BEFORE" ]'

waitlock
out=$($U undo 2>&1); echo "$out" | sed 's/^/    | /'
ok "one undo brings the newer version back (offline, from the backup)" '[ "$(ver $PKG)" = "$NEW" ] && echo "$out" | grep -q "FIXED undid"'
ok "hold released" '! apt-mark showhold | grep -qx "$PKG"'
ok "files match the package checksums after undo" '[ -z "$(dpkg -V $PKG 2>&1)" ]'

# --- 2. same again, but the older version is no longer on the computer: fetched from the official archive
apt_ clean
waitlock
out=$($U rollback 1 2>&1); echo "$out" | sed 's/^/    | /'
ok "rollback by number downloads the older version from the official source" '[ "$(ver $PKG)" = "$OLD" ] && echo "$out" | grep -q "downloaded from this system.s official package source"'
waitlock
out=$($U undo 2>&1)
ok "and undo again" '[ "$(ver $PKG)" = "$NEW" ]'
out=$($U history 2>&1); echo "$out" | sed 's/^/    | /'
ok "history lists both rollbacks as undone" '[ "$(echo "$out" | grep -c "\[undone\]")" -ge 2 ]'

# --- 3. kernel: start the earlier kernel (GRUB), then undo; no restart
CUR=$(uname -r)
if [ -f /boot/grub/grub.cfg ] && command -v update-grub >/dev/null; then
  FAKEK="$(echo "$CUR" | sed -E 's/^([0-9]+\.[0-9]+\.[0-9]+)-[0-9]+/\1-1/')"
  cp "/boot/vmlinuz-$CUR" "/boot/vmlinuz-$FAKEK"; cp "/boot/initrd.img-$CUR" "/boot/initrd.img-$FAKEK"; mkdir -p "/lib/modules/$FAKEK"
  update-grub >/dev/null 2>&1
  cp /etc/default/grub /tmp/undo-test-grub.before
  out=$($U kernel 2>&1); echo "$out" | sed 's/^/    | /'
  ok "GRUB set to start the earlier kernel" 'grep -q "^GRUB_DEFAULT=\".*gnulinux-$FAKEK-advanced" /etc/default/grub && grep -q "set default=\".*gnulinux-$FAKEK-advanced" /boot/grub/grub.cfg'
  out=$($U undo 2>&1)
  ok "undo puts GRUB back" 'cmp -s /etc/default/grub /tmp/undo-test-grub.before && ! grep -q "gnulinux-$FAKEK-advanced\"" /boot/grub/grub.cfg'
fi

# --- 4. bad input and the offline unit tests on this system
out=$($U rollback 99 2>&1); ok "bad number explained" 'echo "$out" | grep -q "no change number 99"'
out=$(python3 "$HERE/undo.py" --days abc 2>&1); ok "bad days explained" 'echo "$out" | grep -q "number of days"'
out=$(python3 "$HERE/undo.py" --root /nonexistent list 2>&1); ok "bad root explained" 'echo "$out" | grep -q "doesn.t exist"'
python3 "$HERE/tests/test_undo.py" >/tmp/undo-unit.log 2>&1; ok "unit tests pass here" 'tail -1 /tmp/undo-unit.log | grep -q OK'
ok "no personal data in the logs" '! grep -rqiE "$(hostname)|$(logname 2>/dev/null || echo nobody-here)" "$S/Undo" 2>/dev/null'
echo "$pass passed, $fail failed"
[ $fail = 0 ]
