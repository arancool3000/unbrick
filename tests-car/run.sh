#!/bin/sh
# Runs cardoctor.py against each fake-adapter scenario. Usage: tests-car/run.sh SCENARIO [cardoctor args]
D=$(cd "$(dirname "$0")" && pwd); S=$1; shift
python3 "$D/fake_elm327.py" "$S" > "$D/.port.$$" & P=$!
sleep 0.5; PORT=$(cat "$D/.port.$$"); rm -f "$D/.port.$$"
python3 "$D/../ScanAndFix/cardoctor.py" --port "$PORT" --samples 4 --out "${OUT:-/tmp}" "$@"; R=$?
kill $P; exit $R
