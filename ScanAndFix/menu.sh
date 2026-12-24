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
  │                 UNBRICK                   │
  └───────────────────────────────────────────┘
EOF
stopped=no
for ((s=WAIT; s>0; s--)); do
  printf '\r  Automatic repair starts in %2d s.  Press any key to choose something else.  ' "$s"
  if ! { : </dev/tty; } 2>/dev/null; then sleep 1; continue; fi   # no keyboard to listen to: still count down
  if read -r -s -n 1 -t 1 _ </dev/tty 2>/dev/null; then stopped=yes; break; fi
done
echo
if [ "$stopped" = no ]; then
  echo "  Starting automatic repair (safe fixes only; viruses are quarantined)..."
  MODE=auto bash "$SCAN"; exit
fi

# Linux-only choices are shown only where they work
LIN=""; [ "$(uname -s)" = Linux ] && LIN="
    9  ActiveRepair: keep a failing memory card alive (Raspberry Pi, servers)
    m  Move this running system off a failing memory card onto a USB drive"
page() { if command -v less >/dev/null 2>&1; then less "$1"; else cat "$1"; fi; }
while true; do
  while read -r -s -n 1 -t 0.01 _ </dev/tty 2>/dev/null; do :; done   # the rest of an arrow key isn't a choice
  cat <<EOF

    1  Fix everything automatically   (safe fixes, quarantine viruses)
    2  Scan only                      (change nothing, just report)
    3  Scan, and ask me before each fix
    4  Ask an AI about the last report (Claude or ChatGPT)
    5  Recover deleted files
    6  Show the last report
    7  Protect a folder now / heal it later   (works offline)
    8  Phones: iPhone and Android$LIN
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
    6) r=$(ls -t "$STICK"/Reports/*.txt 2>/dev/null | grep -v -- '-ai.txt' | head -1); if [ -n "$r" ]; then page "$r"; else echo "  No reports yet. Choose 2 to make one."; fi;;
    7) read -r -p "  p = protect a folder, h = heal it: " ph </dev/tty; read -r -p "  Folder: " fo </dev/tty
       # never protect after a failed heal: that would save the damaged files as the good ones
       case "$ph" in h|H) bash "$DIR/protect-heal.sh" heal "$fo";; p|P) bash "$DIR/protect-heal.sh" protect "$fo";; *) echo "  Type p or h.";; esac;;
    8) bash "$DIR/phones.sh";;
    9) [ -n "$LIN" ] || { echo "  That one is for Linux computers."; continue; }
       read -r -p "  Type on, off or status: " ar </dev/tty; bd=""
       case "$ar" in on) read -r -p "  Where should the hourly backup go? (user@host:/path or a USB drive's folder; Enter = no backup): " bd </dev/tty;; esac
       bash "$DIR/activerepair.sh" "${ar:-status}" "$bd";;
    m|M) [ -n "$LIN" ] || { echo "  That one is for Linux computers."; continue; }
       lsblk -d -o NAME,SIZE,MODEL,TRAN; read -r -p "  New USB drive (e.g. /dev/sda): " nd </dev/tty; sudo bash "$DIR/live-migrate.sh" "$nd";;
    c|C) page "$STICK/Guide/Chromebook.md";;
    q|Q) exit 0;;
    *) echo "  Type a number from the list.";;
  esac
done
