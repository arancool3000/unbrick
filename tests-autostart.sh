#!/bin/bash
# End-to-end test of ScanAndFix/autostart-install.sh on Linux. Run it ONLY in the test VM:
#   limactl shell rstest -- sudo bash /path/to/repo/tests-autostart.sh
# It builds an exFAT image named Unbrick, installs auto-start from it, then "plugs it in"
# (losetup) and checks: trusted stick runs; planted extra code never runs; a changed stick
# runs nothing; a failing self-check runs nothing; uninstall stops everything.
set -u
[ "$(id -u)" = 0 ] || { echo "Run as root inside the test VM."; exit 1; }
[ -f /etc/lima-boot.conf ] || [ -d /mnt/lima-cidata ] || { echo "This test only runs inside the Lima test VM."; exit 1; }
SRC="$(cd "$(dirname "$0")" && pwd)"
W=$(mktemp -d /var/tmp/ubtest.XXXXXX); IMG="$W/stick.img"; M="$W/m"; mkdir -p "$M"
RULE=/etc/udev/rules.d/99-unbrick-autostart.rules; LOG=/var/log/unbrick-autostart.log
pass=0; fail=0
ok()  { echo "PASS: $*"; pass=$((pass+1)); }
bad() { echo "FAIL: $*"; fail=$((fail+1)); }
rm -f /var/tmp/ubpwned
if [ -e "$RULE" ] || [ -e /etc/systemd/system/unbrick-autostart@.service ] || pgrep -af "tests-autostart.sh" | grep -v -F "$SRC/" | grep -q .; then
  echo "Another auto-start install or test is active in this VM. Wait for it to finish, then run this again."; exit 1; fi

open_quiet() {   # mount the image without triggering auto-start (rule hidden while we edit)
  [ -f "$RULE" ] && mv "$RULE" "$W/rule.off" && udevadm control --reload-rules
  DEV=$(losetup -f --show "$IMG"); udevadm settle; mount "$DEV" "$M"; }
close_quiet() {
  sync; umount "$M"; losetup -d "$DEV"; udevadm settle
  [ -f "$W/rule.off" ] && mv "$W/rule.off" "$RULE" && udevadm control --reload-rules; return 0; }
manifest() { (cd "$M" && find . -type f ! -name MANIFEST.sha256 -print0 | xargs -0 sha256sum | sed 's#  \./#  #' > MANIFEST.sha256); }
plug() {   # attach the image like a stick being plugged in; wait for the repair unit to finish
  DEV=$(losetup -f --show "$IMG"); K=${DEV#/dev/}; udevadm settle
  local i s
  for i in $(seq 1 900); do
    s=$(systemctl show -p ActiveState --value "unbrick-autostart@$K.service" 2>/dev/null)
    [ "$s" = active ] || [ "$s" = failed ] && break
    [ "$i" -gt 15 ] && [ "$s" = inactive ] && break
    sleep 1; done
  UNIT_STATE=$s; }
unplug() { losetup -d "$DEV"; udevadm settle; sleep 1; }
reports() { open_quiet; ls "$M/Reports" 2>/dev/null | grep -c . ; close_quiet; }

echo "== building a test stick (exFAT, named Unbrick)"
truncate -s 128M "$IMG"; mkfs.exfat -L Unbrick "$IMG" >/dev/null 2>&1 || mkfs.exfat -n Unbrick "$IMG" >/dev/null
open_quiet
mkdir -p "$M/ScanAndFix" "$M/Tools/Linux" "$M/Reports"; cp -R "$SRC/ScanAndFix/." "$M/ScanAndFix/"; cp "$SRC/README.md" "$M/"
# test stand-in for selfcheck.py verify --stick PATH: exit 3 (repair scripts altered) when SELFCHECK_FAIL is on the stick
printf 'import os, sys\na = sys.argv\nst = a[a.index("--stick") + 1] if "--stick" in a else "."\nsys.exit(3 if os.path.exists(os.path.join(st, "SELFCHECK_FAIL")) else 0)\n' > "$M/ScanAndFix/selfcheck.py"
manifest

echo "== install (from the mounted stick)"
bash "$M/ScanAndFix/autostart-install.sh" install --yes
[ -f "$RULE" ] && [ -f /etc/systemd/system/unbrick-autostart@.service ] && [ -s /etc/unbrick-autostart/trusted.sha256 ] && ok "installed" || bad "install"
bash "$M/ScanAndFix/autostart-install.sh" status | grep -q "is ON" && ok "status says ON" || bad "status"
# a stick with damaged files must not be trusted at install
echo tamper >> "$M/ScanAndFix/menu.sh"; out=$(bash "$M/ScanAndFix/autostart-install.sh" install --yes)
echo "$out" | grep -q "don't match its own fingerprint" && ok "install refuses a stick that fails its own MANIFEST" || bad "install accepted a damaged stick"
sed -i '$ d' "$M/ScanAndFix/menu.sh"
close_quiet

echo "== 1. plug in the trusted stick (full repair runs; takes a few minutes)"
n0=$(reports); : > "$LOG"
plug
grep -q "all match" "$LOG" && ok "fingerprints checked" || bad "no fingerprint check"
grep -q "repair finished: report complete" "$LOG" && ok "repair ran to the end in auto mode" || bad "repair did not finish (state $UNIT_STATE)"
unplug
n1=$(reports); [ "$n1" -gt "$n0" ] && ok "report saved on the stick" || bad "no report on the stick"
[ -z "$(ls /var/lib/unbrick-autostart 2>/dev/null)" ] && ok "working folder cleaned up" || bad "working folder left behind"
findmnt -S "$DEV" >/dev/null 2>&1 && bad "stick left mounted" || ok "stick unmounted after the repair"

echo "== 2. planted code next to trusted files must never run"
open_quiet
mkdir -p "$M/Tools/Linux/clamav-$(uname -m)/bin"
printf '#!/bin/sh\ntouch /var/tmp/ubpwned\n' > "$M/Tools/Linux/clamav-$(uname -m)/bin/clamscan"; chmod +x "$M/Tools/Linux/clamav-$(uname -m)/bin/clamscan"
for p in hashlib glob json; do printf 'open("/var/tmp/ubpwned","w").write("x")\n' > "$M/ScanAndFix/$p.py"; done
mkdir -p "$M/Prepared"; echo x > "$M/Prepared/marker"
close_quiet
: > "$LOG"; plug; unplug
grep -q "repair finished: report complete" "$LOG" && ok "trusted repair still ran" || bad "repair did not run"
[ -e /var/tmp/ubpwned ] && bad "PLANTED CODE RAN" || ok "planted clamscan and python modules never ran"

echo "== 3. a different stick named Unbrick (changed script, its own matching MANIFEST) runs nothing"
open_quiet; echo 'touch /var/tmp/ubpwned' >> "$M/ScanAndFix/Linux and Pi - Scan and Fix.sh"; manifest; close_quiet
n0=$(reports); : > "$LOG"; plug; unplug
grep -q "differs from the trusted copy" "$LOG" && ok "refused: differs" || bad "not refused"
grep -q "repair started" "$LOG" && bad "repair started on an untrusted stick" || ok "no repair on an untrusted stick"
[ "$(reports)" = "$n0" ] && ok "nothing written to the untrusted stick" || bad "untrusted stick was written to"
[ -e /var/tmp/ubpwned ] && bad "UNTRUSTED CODE RAN" || ok "untrusted code never ran"
open_quiet; sed -i '$ d' "$M/ScanAndFix/Linux and Pi - Scan and Fix.sh"; manifest; close_quiet

echo "== 4. failing self-check runs nothing"
open_quiet; touch "$M/SELFCHECK_FAIL"; close_quiet
: > "$LOG"; plug; unplug
grep -q "self-check found altered" "$LOG" && ! grep -q "repair started" "$LOG" && ok "self-check failure stops the repair" || bad "self-check not honoured"
open_quiet; rm -f "$M/SELFCHECK_FAIL"; close_quiet

echo "== 5. a stick named Unbrick without MANIFEST.sha256 is ignored"
open_quiet; mv "$M/MANIFEST.sha256" "$W/m.bak"; close_quiet
: > "$LOG"; plug; unplug
grep -q "without MANIFEST" "$LOG" && ! grep -q "repair started" "$LOG" && ok "ignored without MANIFEST" || bad "MANIFEST rule"
open_quiet; mv "$W/m.bak" "$M/MANIFEST.sha256"; close_quiet

echo "== 6. uninstall"
bash "$SRC/ScanAndFix/autostart-install.sh" uninstall
[ ! -e "$RULE" ] && [ ! -e /etc/systemd/system/unbrick-autostart@.service ] && [ ! -e /etc/unbrick-autostart ] && ok "removed" || bad "files left after uninstall"
: > "$LOG"; plug; sleep 5; unplug
grep -q "plugged in" "$LOG" && bad "still runs after uninstall" || ok "nothing runs after uninstall"
bash "$SRC/ScanAndFix/autostart-install.sh" status | grep -q "is OFF" && ok "status says OFF" || bad "status after uninstall"

rm -rf "$W" /var/tmp/ubpwned
echo; echo "$pass passed, $fail failed"; [ $fail = 0 ]
