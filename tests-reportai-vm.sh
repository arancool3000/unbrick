#!/bin/bash
# Test the report page, the error explainer and hardware-tagged learning in the Lima VM "rstest", on its real logs.
#   bash tests-reportai-vm.sh            (run on the Mac; needs build/ub/downloads from ./build.sh 16)
# Uses a throwaway stick in <build>/reportai-test/stick. Models are linked, never copied into the repo.
# The 0.5B model is only for testing in the small VM (2 GB); put it in <build>/reportai-test/models/ by hand:
#   https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/qwen2.5-0.5b-instruct-q4_k_m.gguf
set -u
REPO="$(cd "$(dirname "$0")" && pwd)"
if [ -z "${BUILD:-}" ]; then for c in "$REPO/../build" "$REPO/../../build"; do [ -d "$c" ] && BUILD="$(cd "$c" && pwd)" && break; done; fi
[ -n "${BUILD:-}" ] || { echo "Set BUILD to the folder that holds ub/downloads (it is mounted in the VM)."; exit 1; }
T="$BUILD/reportai-test"; S="$T/stick"; D="$BUILD/ub/downloads"
rm -rf "$S/ScanAndFix" "$S/tests-reportai"; mkdir -p "$S/Tools/AI" "$S/Reports" "$S/Learned"
cp -R "$REPO/ScanAndFix" "$REPO/tests-reportai" "$S/"
for f in "$D/llama-b13535-bin-ubuntu-arm64.tar.gz" "$D/llama-b13535-bin-ubuntu-x64.tar.gz" "$D"/qwen2.5-*.gguf "$T"/models/*.gguf; do
  [ -f "$f" ] && [ ! -e "$S/Tools/AI/$(basename "$f")" ] && ln "$f" "$S/Tools/AI/" 2>/dev/null
done
fail=0
run() { echo "--- $1"; shift; limactl shell rstest -- bash -c "cd '$S' && $*" || fail=1; }
run "unit tests (user)" "python3 -W ignore -m unittest discover -s tests-reportai 2>&1 | tail -1 | grep -q OK && echo OK"
run "unit tests (root)" "sudo python3 -W ignore -m unittest discover -s tests-reportai 2>&1 | tail -1 | grep -q OK && echo OK"
run "explain, real logs, offline AI if memory allows" "grep MemAvailable /proc/meminfo; sudo python3 ScanAndFix/explain.py --stick '$S' 2>/dev/null | grep -v Traceback"
run "explain as a normal user (fewer logs readable)" "python3 ScanAndFix/explain.py --stick '$S' --no-ai --no-save 2>&1 | grep -v Traceback | head -6"
run "report page from the newest real report" "R=\$(sudo ls -t /root/stick/Reports/*.txt '$S'/Reports/*.txt 2>/dev/null | grep -v -e -ai | head -1); [ -n \"\$R\" ] && sudo cp \"\$R\" Reports/ 2>/dev/null; python3 ScanAndFix/report_html.py"
run "share page has no host or user name" "F=\$(ls -t Reports/report-*-share.html | head -1); ! grep -q -i -e \"\$(hostname)\" -e \"\$(id -un)\" \"\$F\" && echo clean"
run "hardware tag" "python3 ScanAndFix/learnhw.py tag"
run "learn.sh record + recall" "R=\$(ls -t Reports/*.txt | grep -v -e -ai | head -1); printf '\$ echo test\n' > /tmp/rai-log.txt; bash ScanAndFix/learn.sh record \"\$R\" /tmp/rai-log.txt partly; bash ScanAndFix/learn.sh recall \"\$R\" | head -4"
[ $fail = 0 ] && echo "ALL VM CHECKS RAN" || echo "SOME VM CHECKS FAILED"
exit $fail
