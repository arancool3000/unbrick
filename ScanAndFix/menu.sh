#!/bin/bash
# Start menu (Mac, Linux, Raspberry Pi). Counts down 10 seconds, then fixes everything safe by itself.
# Press any key during the countdown to stop it and choose instead.
DIR="$(cd "$(dirname "$0")" && pwd)"; STICK="$(dirname "$DIR")"
case "$(uname -s)" in
  Darwin) SCAN="$DIR/Mac - Scan and Fix.command";;
  *)      SCAN="$DIR/Linux and Pi - Scan and Fix.sh";;
esac
WAIT=${WAIT:-10}

clear 2>/dev/null
cat <<'EOF'
  ┌───────────────────────────────────────────┐
  │              REPAIR STICK                 │
  └───────────────────────────────────────────┘
EOF
stopped=no
for ((s=WAIT; s>0; s--)); do
  printf '\r  Auto-fix starts in %2d s.  Press any key to stop and choose.  ' "$s"
  if ! { : </dev/tty; } 2>/dev/null; then sleep 1; continue; fi   # no keyboard to listen to: still count down
  if read -r -s -n 1 -t 1 _ </dev/tty 2>/dev/null; then stopped=yes; break; fi
done
echo
if [ "$stopped" = no ]; then
  echo "  Starting automatic repair (safe fixes only; viruses are quarantined)..."
  MODE=auto bash "$SCAN"; exit
fi

while true; do
  cat <<'EOF'

    1  Fix everything automatically   (safe fixes, quarantine viruses)
    2  Scan only                      (change nothing, just report)
    3  Scan, and ask me before each fix
    4  Ask an AI to fix it            (Claude / ChatGPT)
    5  Recover deleted files
    6  Show the last report
    7  Protect a folder now / heal it later   (works offline)
    8  Phones: iPhone and Android
    9  ActiveRepair: keep a failing SD card alive (Pi / Linux servers)
    m  Live Migrate: move a running Pi/Linux system off a failing SD card onto USB
    c  Chromebook help
    q  Quit
EOF
  read -r -p "  Choose: " c </dev/tty || exit 0   # the window was closed
  case $c in
    1) MODE=auto bash "$SCAN";;
    2) MODE=scan bash "$SCAN";;
    3) MODE=ask  bash "$SCAN";;
    4) bash "$DIR/ai-help.sh";;
    5) bash "$DIR/recover.sh";;
    6) r=$(ls -t "$STICK"/Reports/*.txt 2>/dev/null | grep -v -- '-ai.txt' | head -1); [ -n "$r" ] && less "$r" || echo "  No reports yet.";;
    7) read -r -p "  p = protect a folder, h = heal it: " ph </dev/tty; read -r -p "  Folder: " fo </dev/tty
       # never protect after a failed heal: that would save the damaged files as the good ones
       case "$ph" in h|H) bash "$DIR/protect-heal.sh" heal "$fo";; p|P) bash "$DIR/protect-heal.sh" protect "$fo";; *) echo "  Type p or h.";; esac;;
    8) bash "$DIR/phones.sh";;
    9) read -r -p "  on / off / status: " ar </dev/tty; read -r -p "  Backup to (user@host:/path, Enter = none): " bd </dev/tty; sudo bash "$DIR/activerepair.sh" "$ar" "$bd";;
    m|M) lsblk -d -o NAME,SIZE,MODEL,TRAN; read -r -p "  New USB drive (e.g. /dev/sda): " nd </dev/tty; sudo bash "$DIR/live-migrate.sh" "$nd";;
    c|C) less "$STICK/Guide/Chromebook.md";;
    q|Q) exit 0;;
    *) echo "  Type a number from the list.";;
  esac
done
