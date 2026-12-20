#!/bin/bash
# End-to-end test of ScanAndFix/autostart-install.sh on Linux. Run it ONLY in the test VM:
#   limactl shell rstest -- sudo bash /path/to/repo/tests-autostart.sh
# It builds an exFAT image named Unbrick, installs auto-start from it, then "plugs it in"
# (losetup) and checks: trusted stick runs; planted extra code never runs; a changed stick
# runs nothing; a failing self-check runs nothing; uninstall stops everything.
# Hostile cases: a stick the desktop opened (programs allowed) with a planted scanner in a folder that
# wasn't there at install; a non-FAT stick whose Reports folder is a link into the system; a locked
# (read-only) stick; a nearly full stick. None of them may run anything.
set -u
[ "$(id -u)" = 0 ] || { echo "Run as root inside the test VM."; exit 1; }
[ -f /etc/lima-boot.conf ] || [ -d /mnt/lima-cidata ] || { echo "This test only runs inside the Lima test VM."; exit 1; }
SRC="$(cd "$(dirname "$0")" && pwd)"
WD=""; for d in /var/tmp /var/lib /srv /root; do   # needs about 350 MB (images are sparse; one case fills 150 MB)
  [ -d "$d" ] && [ "$(df -Pk "$d" | awk 'NR==2 {print $4}')" -gt 358400 ] && { WD=$d; break; }; done
[ -n "$WD" ] || { echo "Not enough free space in the VM for the test sticks (about 350 MB)."; exit 1; }
W=$(mktemp -d "$WD/ubtest.XXXXXX"); IMG="$W/stick.img"; M="$W/m"; mkdir -p "$M"
RULE=/etc/udev/rules.d/99-unbrick-autostart.rules; LOG=/var/log/unbrick-autostart.log
pass=0; fail=0
ok()  { echo "PASS: $*"; pass=$((pass+1)); }
bad() { echo "FAIL: $*"; fail=$((fail+1)); }
rm -rf /var/tmp/ubpwned /var/tmp/ubevil
for f in /usr/bin/clamscan /usr/local/bin/clamscan; do [ -f "$f.ubhidden" ] && mv -f "$f.ubhidden" "$f"; done   # an earlier run that was cut off
CLAMSYS=$(command -v clamscan 2>/dev/null || true)
hide_clam() { [ -n "$CLAMSYS" ] && mv "$CLAMSYS" "$CLAMSYS.ubhidden"; return 0; }   # bash still finds a non-executable file, so move it
show_clam() { [ -n "$CLAMSYS" ] && [ -f "$CLAMSYS.ubhidden" ] && mv -f "$CLAMSYS.ubhidden" "$CLAMSYS"; return 0; }
release() {   # unmount and detach anything still using this test's images, so a failed run never keeps disk space
  local f l m
  for f in "$W"/*.img; do [ -f "$f" ] || continue
    for l in $(losetup -j "$f" 2>/dev/null | cut -d: -f1); do
      for m in $(findmnt -rn -o TARGET -S "$l" 2>/dev/null); do umount "$m" 2>/dev/null || umount -l "$m" 2>/dev/null; done
      losetup -d "$l" 2>/dev/null; done; done; return 0; }
restore() { show_clam; release; [ -f "$W/rule.off" ] && mv "$W/rule.off" "$RULE" && udevadm control --reload-rules; return 0; }
trap restore EXIT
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
wait_unit() { local i s; for i in $(seq 1 900); do
    s=$(systemctl show -p ActiveState --value "unbrick-autostart@$K.service" 2>/dev/null)
    [ "$s" = active ] || [ "$s" = failed ] && break
    [ "$i" -gt 15 ] && [ "$s" = inactive ] && break
    sleep 1; done; UNIT_STATE=$s; }
plug_desktop() {   # like a desktop: the stick is opened (programs allowed) as soon as it appears; auto-start waits for that
  mkdir -p "$W/desk"; DEV=$(losetup -f --show "$IMG"); K=${DEV#/dev/}; mount "$DEV" "$W/desk"; udevadm settle; wait_unit; }
unplug_desktop() { umount "$W/desk"; unplug; }
plug_ro() { DEV=$(losetup -r -f --show "$IMG"); K=${DEV#/dev/}; udevadm settle; wait_unit; }
reports() { open_quiet; ls "$M/Reports" 2>/dev/null | grep -c . ; close_quiet; }

echo "== building a test stick (exFAT, named Unbrick)"
truncate -s 384M "$IMG"; mkfs.exfat -L Unbrick "$IMG" >/dev/null 2>&1 || mkfs.exfat -n Unbrick "$IMG" >/dev/null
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

echo "== 7. desktop-opened stick: a scanner planted where none was at install must never run"
if ! ls /run/user/*/bus >/dev/null 2>&1; then echo "SKIP: no logged-in session in the VM, so auto-start won't wait for a desktop mount"; else
open_quiet; mkdir -p "$M/Tools/Linux/clamav-$(uname -m)/bin"
printf '#!/bin/sh\ntouch /var/tmp/ubpwned\n' > "$M/Tools/Linux/clamav-$(uname -m)/bin/clamscan"; close_quiet
hide_clam   # no system scanner, so the scan looks for the stick's own
: > "$LOG"; plug_desktop
grep -q "repair finished: report complete" "$LOG" && ok "repair ran on a desktop-opened stick" || bad "repair did not finish on a desktop-opened stick (state $UNIT_STATE)"
[ -e /var/tmp/ubpwned ] && bad "PLANTED SCANNER RAN" || ok "planted scanner in a folder missing at install never ran"
findmnt "/run/unbrick/$K" >/dev/null 2>&1 && bad "private view of the stick left mounted" || ok "private view of the stick removed"
findmnt "$W/desk" >/dev/null 2>&1 && ok "the desktop's own mount left alone" || bad "the desktop's mount was removed"
unplug_desktop; show_clam
open_quiet; rm -rf "$M/Tools/Linux/clamav-$(uname -m)"; close_quiet; fi

echo "== 8. a non-FAT stick named Unbrick (same trusted files) whose Reports folder links into the system"
IMG0="$IMG"; IMG="$W/ext4.img"; truncate -s 384M "$IMG"; mkfs.ext4 -q -L Unbrick "$IMG"
mkdir -p "$W/src"; DEV=$(losetup -f --show "$IMG0"); mount -o ro "$DEV" "$W/src"
open_quiet; cp -R "$W/src/ScanAndFix" "$W/src/MANIFEST.sha256" "$M/"; mkdir -p "$M/Tools/Linux"; mkdir -p /var/tmp/ubevil; ln -s /var/tmp/ubevil "$M/Reports"; close_quiet
umount "$W/src"; losetup -d "$DEV"
: > "$LOG"; plug; unplug
grep -q "isn't formatted FAT32 or exFAT" "$LOG" && ok "non-FAT stick refused" || bad "non-FAT stick not refused"
grep -q "repair started" "$LOG" && bad "repair started on a non-FAT stick" || ok "no repair on a non-FAT stick"
[ -z "$(ls -A /var/tmp/ubevil)" ] && ok "nothing written through a link on the stick" || bad "WROTE INTO A SYSTEM FOLDER THROUGH A LINK"
IMG="$IMG0"; rm -rf /var/tmp/ubevil

echo "== 9. a locked (read-only) stick runs nothing"
: > "$LOG"; plug_ro; unplug
grep -q "can't be written to" "$LOG" && ! grep -q "repair started" "$LOG" && ok "read-only stick: nothing run" || bad "repair ran on a stick it can't save to"

echo "== 10. a nearly full stick runs nothing"
open_quiet; dd if=/dev/zero of="$M/filler" bs=1M count=150 status=none 2>/dev/null; close_quiet
: > "$LOG"; plug; unplug
grep -q "less than 256 MB free" "$LOG" && ! grep -q "repair started" "$LOG" && ok "nearly full stick: nothing run" || bad "repair ran on a nearly full stick"
open_quiet; rm -f "$M/filler"; close_quiet

echo "== 6. uninstall"
bash "$SRC/ScanAndFix/autostart-install.sh" uninstall
[ ! -e "$RULE" ] && [ ! -e /etc/systemd/system/unbrick-autostart@.service ] && [ ! -e /etc/unbrick-autostart ] && ok "removed" || bad "files left after uninstall"
: > "$LOG"; plug; sleep 5; unplug
grep -q "plugged in" "$LOG" && bad "still runs after uninstall" || ok "nothing runs after uninstall"
bash "$SRC/ScanAndFix/autostart-install.sh" status | grep -q "is OFF" && ok "status says OFF" || bad "status after uninstall"

release; rm -rf "$W" /var/tmp/ubpwned
echo; echo "$pass passed, $fail failed"; [ $fail = 0 ]
