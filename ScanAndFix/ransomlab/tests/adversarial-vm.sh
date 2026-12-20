#!/bin/bash
# Adversarial test of ransomlab on Linux (run as root in a throwaway VM). Harmless probes only.
#   sudo bash adversarial-vm.sh [chaoslab-dir]
# Prints PASS/FAIL lines. Uses /var/tmp/rlab-adv as scratch.
HERE="$(cd "$(dirname "$0")" && pwd)"; L="$(dirname "$HERE")"; C="${1:-}"
W=/var/tmp/rlab-adv; rm -rf "$W"; mkdir -p "$W"
ok() { echo "PASS $*"; }; bad() { echo "FAIL $*"; }

echo "== escape probe through a real detonation"
cp "$HERE/escape_probe.py" "$W/probe.py"
python3 "$L/detonate.py" "$W/probe.py" --work "$W/run1" --seconds 20 > "$W/run1.out" 2>&1
python3 "$HERE/check_probe.py" "$W/run1/fakenet/sample.log"
pgrep -x rlab-survivor >/dev/null && bad "a hidden sample process outlived the lab" || ok "no sample process outlived the lab"
ip netns list | grep -q rlab && bad "lab network left behind" || ok "lab network removed"
iptables -S | grep -q rlab && bad "lab firewall rules left behind" || ok "lab firewall rules removed"
[ -e "$W/run1/sample.py" ] && bad "live sample copy left on disk" || ok "live sample copy removed"
[ "$(stat -c %a "$W/run1")" = 700 ] && ok "work folder is private (0700)" || bad "work folder is not private"
grep -q Traceback "$W/run1.out" && bad "traceback shown" || ok "no traceback shown"

echo "== disk filler / fork bomb"
cat > "$W/filler.py" <<'PY'
import os, sys
d = sys.argv[1]
try:
    with open(os.path.join(d, "big.bin"), "wb") as f:
        while True: f.write(b"\0" * (1 << 20))
except OSError as e: print("filler stopped:", e.errno, flush=True)
n = 0
try:
    while n < 5000:
        if os.fork() == 0:
            import time; time.sleep(30); os._exit(0)
        n += 1
except OSError as e: print("forks stopped at", n, flush=True)
PY
before=$(df -m /var/tmp | awk 'NR==2{print $4}')
python3 "$L/detonate.py" "$W/filler.py" --work "$W/run2" --seconds 12 > "$W/run2.out" 2>&1
after=$(df -m /var/tmp | awk 'NR==2{print $4}')
grep -q "filler stopped" "$W/run2/fakenet/sample.log" && ok "disk filler was stopped by a limit" || bad "disk filler not stopped"
grep -q "forks stopped at" "$W/run2/fakenet/sample.log" && ok "fork bomb was stopped by the process limit ($(grep -o 'forks stopped at [0-9]*' "$W/run2/fakenet/sample.log"))" || bad "fork bomb not stopped"
[ $((before - after)) -lt 50 ] && ok "host disk not filled (free MB before $before after $after)" || bad "host disk filled"

echo "== process-name path trick (memory dump)"
cat > "$W/namer.py" <<'PY'
import ctypes, os, sys, time
ctypes.CDLL(None).prctl(15, b"../../../../x", 0, 0, 0)
key = os.urandom(32); buf = bytearray(key) * 100
time.sleep(60)
PY
python3 "$L/detonate.py" "$W/namer.py" --work "$W/run3" --seconds 30 > "$W/run3.out" 2>&1
ls /x-*.mem /var/x-*.mem /var/tmp/x-*.mem 2>/dev/null | grep -q . && bad "memory dump escaped via the process name" || ok "memory dump stayed in the lab"

if [ -n "$C" ]; then
  echo "== functionality kept: chaoslab variants"
  python3 "$L/detonate.py" "$C/checkin_ransom.py" --work "$W/run4" --seconds 40 --json > "$W/run4.out" 2>&1
  grep -q "gave the files back by itself" "$W/run4.out" && ok "self-decrypt after fake 'paid' still works" || bad "self-decrypt variant broke"
  python3 "$L/detonate.py" "$C/callhome_ransom.py" --work "$W/run5" --seconds 25 --json > "$W/run5.out" 2>&1
  grep -q "unlock the honeypots" "$W/run5.out" && ok "leaked key still caught and proven" || bad "leaked-key variant broke"
fi
