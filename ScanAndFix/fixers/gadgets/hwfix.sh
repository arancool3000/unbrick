#!/bin/bash
# Unbrick hardware workarounds for Mac and Linux / Raspberry Pi (bash 3.2 compatible).
# Hardware that is failing can't be fixed in software, but many symptoms can be worked around safely.
#
#   hwfix.sh [scan]              look at everything below and change nothing (MODE=auto also applies the safe fixes)
#   hwfix.sh display             screen going black or flickering: GPU / WindowServer crashes, driver errors
#   hwfix.sh display-fix WHAT    Linux: psr | dc | amd-psr | amd-sg | nomodeset    Mac (two graphics chips): integrated | auto
#   hwfix.sh ram                 memory errors reported by the computer; how to run MemTest86+ from the stick
#   hwfix.sh ram-fence ADDR...   Linux: keep the kernel away from bad memory found by MemTest86+ (0x... addresses)
#   hwfix.sh disk                signs a disk is failing
#   hwfix.sh clone SRC DEST      copy a failing disk to an image file first (ddrescue if present), never writes to SRC
#   hwfix.sh repair-copy IMAGE   repair the file systems inside the copy, not the failing disk
#   hwfix.sh battery             capacity, cycles, charger; hwfix.sh charge-limit 80|off (Linux laptops that support it)
#   hwfix.sh power-check         exit 0 when it is safe to start a long repair (on mains, or battery above 50%)
#   hwfix.sh heat [SECONDS]      log temperatures and the busiest programs, check for throttling and stopped fans
#   hwfix.sh clock               dead clock (CMOS) battery signs
#   hwfix.sh undo [RUN]          put back everything a run changed (latest if not given);  hwfix.sh runs  lists them
# Every change is backed up first and logged; nothing is deleted. Output is plain English, never raw errors.
export LC_ALL=C
OSN=$(uname -s)
HERE="$(cd "$(dirname "$0")" && pwd)"
STICK="${UNBRICK_STICK:-$(cd "$HERE/../../.." 2>/dev/null && pwd)}"
ROOT="${HWFIX_ROOT:-}"                      # tests: work on a copy of /etc and /boot under this folder
MODE="${MODE:-ask}"
# the app may run this as administrator, whose home folder isn't the person's
PHOME="${UNBRICK_HOME:-}"
if [ -z "$PHOME" ] && [ -n "${SUDO_USER:-}" ]; then PHOME=$(eval echo "~$SUDO_USER"); fi
[ -d "$PHOME" ] || PHOME="$HOME"
PROBLEMS=0; FIRST=""; UNSEEN=""
say()   { echo "$*"; }
found() { echo "FOUND: $*"; PROBLEMS=$((PROBLEMS+1)); [ -n "$FIRST" ] || FIRST="$*"; }
unseen(){ echo "  $*"; [ -n "$UNSEEN" ] || UNSEEN="$*"; }      # something that could not be checked: never an all-clear
closing() {   # one last line: what was found and the best next step
  echo ""
  if [ $PROBLEMS = 0 ] && [ -n "$UNSEEN" ]; then echo "Result: nothing wrong seen, but this isn't an all-clear: $UNSEEN."
  elif [ $PROBLEMS = 0 ]; then echo "Result: nothing wrong found with the hardware Unbrick can check."
  elif [ $PROBLEMS = 1 ]; then echo "Result: 1 thing found. $FIRST."
  else echo "Result: $PROBLEMS things found. Start with this one: $FIRST."; fi; }
fixed() { echo "$(date +%H:%M:%S) FIXED $*"; }
warn()  { echo "$(date +%H:%M:%S) WARNING $*"; }
note()  { echo "  $*"; }
tip()   { echo "  TIP: $*"; }
hint()  { [ "$cmd" = scan ] && [ $PROBLEMS = "$SEEN" ] || tip "$*"; }      # in the full check: only where something was found
step()  { SEEN=$PROBLEMS; echo ""; echo "[hardware] $*"; }
have()  { command -v "$1" >/dev/null 2>&1; }
isroot(){ [ "$(id -u)" = 0 ]; }
ask() {   # ask "question" auto_ok(1/0)
  case "$MODE" in
    scan) echo "  $1 -> skipped (scan only)"; return 1;;
    auto) if [ "${2:-0}" = 1 ]; then echo "  $1 -> yes (automatic, can be undone)"; return 0; fi
          echo "  $1 -> skipped (a person has to say yes to this one)"; return 1;;
  esac
  if [ -r /dev/tty ]; then printf "  %s [y/N] " "$1" >/dev/tty; read -r a </dev/tty 2>/dev/null || a=""; else a=""; fi
  case "$a" in y|Y|yes|YES) return 0;; esac; echo "  -> no"; return 1; }

# ------------------------------------------------------------------ undo log
QBASE=""
qbase() {
  [ -n "$QBASE" ] && return 0
  for d in "$STICK/Quarantine/gadgets-hw" "$PHOME/Unbrick/Quarantine/gadgets-hw"; do
    if mkdir -p "$d" 2>/dev/null && touch "$d/.w" 2>/dev/null; then rm -f "$d/.w"; QBASE="$d"; return 0; fi
  done
  warn "there's nowhere to keep a backup (stick and home folder are read-only), so nothing will be changed"; return 1; }
RUN=""
session() {
  [ -n "$RUN" ] && return 0
  qbase || return 1
  RUN="$(date +%Y-%m-%d_%H%M%S)-$$"; mkdir -p "$QBASE/$RUN/files" || return 1; : > "$QBASE/$RUN/undo.tsv"
  # made as administrator inside the person's own folder: it belongs to them
  case "$QBASE" in "$PHOME"/*) isroot && chown -R "$(ls -ldn "$PHOME" | awk '{print $3":"$4}')" "$QBASE" 2>/dev/null;; esac
  say "UNDO: everything this run changes can be put back with:  bash ScanAndFix/fixers/gadgets/gadgets.sh hw undo $RUN"; }
log_undo() { printf '%s\t%s\t%s\n' "$1" "$2" "$3" >> "$QBASE/$RUN/undo.tsv"; }
backup_file() {   # backup_file PATH -> prints backup path
  local b="$QBASE/$RUN/files/$(wc -l < "$QBASE/$RUN/undo.tsv" | tr -d ' ')-$(basename "$1")"
  cp -p "$1" "$b" 2>/dev/null && cmp -s "$1" "$b" && { log_undo file "$1" "$b"; echo "$b"; return 0; }
  return 1; }

do_undo() {
  qbase || return 1
  local r="$1"
  if [ -z "$r" ]; then r=$(ls -1 "$QBASE" 2>/dev/null | while read -r x; do [ -s "$QBASE/$x/undo.tsv" ] && [ ! -e "$QBASE/$x/undone" ] && echo "$x"; done | tail -1); fi
  if [ -z "$r" ] || [ ! -f "$QBASE/$r/undo.tsv" ]; then say "  Nothing to undo."; return 0; fi
  say "  Undoing run $r"
  local bad=0 regen=0
  # newest change first
  local lines; lines=$(awk '{a[NR]=$0} END{for(i=NR;i>0;i--) print a[i]}' "$QBASE/$r/undo.tsv")
  local IFS_OLD="$IFS"; IFS='
'
  for l in $lines; do
    IFS="$IFS_OLD"
    t=$(printf '%s' "$l" | cut -f1); p=$(printf '%s' "$l" | cut -f2); v=$(printf '%s' "$l" | cut -f3)
    case "$t" in
      file)   cp -p "$p" "$QBASE/$r/files/before-undo-$(date +%H%M%S)-$(basename "$p")" 2>/dev/null   # whatever is there now is kept too
              if { cp -p "$v" "$p"; } 2>/dev/null; then note "put back $(basename "$p")"; case "$p" in *grub*|*cmdline.txt) regen=1;; esac; else bad=$((bad+1)); fi;;
      sysfs)  if { echo "$v" > "$p"; } 2>/dev/null; then note "put back a battery setting"; else bad=$((bad+1)); fi;;
      pmset)  if pmset -a gpuswitch "$v" >/dev/null 2>&1; then note "put back the graphics switching setting"; else bad=$((bad+1)); fi;;
      grubby) if grubby --update-kernel=ALL --remove-args="$v" >/dev/null 2>&1; then note "removed the start-up option again"; else bad=$((bad+1)); fi;;
    esac
    IFS='
'
  done
  IFS="$IFS_OLD"
  [ $regen = 1 ] && regen_boot
  if [ $bad = 0 ]; then touch "$QBASE/$r/undone"; fixed "every change from run $r was put back"; else warn "$bad change(s) could not be put back (run it again as administrator)"; fi; }

# ------------------------------------------------------------------ start-up (kernel) options on Linux
GRUBDEF="$ROOT/etc/default/grub"
PICMD=""; for c in "$ROOT/boot/firmware/cmdline.txt" "$ROOT/boot/cmdline.txt"; do [ -f "$c" ] && { PICMD="$c"; break; }; done

regen_boot() {
  [ -n "${HWFIX_GRUB_UPDATE:-}" ] && { sh -c "$HWFIX_GRUB_UPDATE" >/dev/null 2>&1; return $?; }
  [ -n "$ROOT" ] && return 0
  if have update-grub; then update-grub >/dev/null 2>&1
  elif have grub2-mkconfig && [ -d /boot/grub2 ]; then grub2-mkconfig -o /boot/grub2/grub.cfg >/dev/null 2>&1
  elif have grub-mkconfig && [ -d /boot/grub ]; then grub-mkconfig -o /boot/grub/grub.cfg >/dev/null 2>&1
  else return 1; fi; }   # no GRUB here: the option would never be used

kernel_has() {   # kernel_has key=value
  local k="${1%%=*}"
  if [ -n "$PICMD" ]; then tr ' ' '\n' < "$PICMD" | grep -q -x -F -- "$1"; return $?; fi
  [ -f "$GRUBDEF" ] && grep -E '^GRUB_CMDLINE_LINUX(_DEFAULT)?=' "$GRUBDEF" | tr ' "'"'" '\n\n\n' | grep -q -x -F -- "$1"; }

kernel_add() {   # kernel_add "param" "why" [keep]   keep: leave other values of the same option (memmap)
  local p="$1" keep="${3:-}"
  isroot || [ -n "$ROOT" ] || { warn "changing start-up options needs administrator rights"; return 1; }
  if kernel_has "$p"; then note "start-up option $p is already set"; return 0; fi
  session || return 1
  if [ -z "$ROOT" ] && [ -z "$PICMD" ] && have grubby && [ -d /boot/loader/entries ]; then
    # a memmap option that loses its $ on the way through grubby would leave Linux 1 MB of memory: it could not start
    case "$p" in *\$*) warn "fencing off memory isn't safe to do automatically on this Linux (Fedora family); replace the memory module instead. Nothing was changed"; return 1;; esac
    log_undo grubby "ALL" "$p"
    grubby --update-kernel=ALL --args="$p" >/dev/null 2>&1 || { warn "the start-up option could not be added"; return 1; }
    fixed "added start-up option $p ($2); it takes effect after a restart"; return 0
  fi
  local f="$GRUBDEF"; [ -n "$PICMD" ] && f="$PICMD"
  [ -f "$f" ] || { warn "no start-up configuration found (not GRUB or Raspberry Pi); add $p by hand"; return 1; }
  backup_file "$f" >/dev/null || { warn "could not back up the start-up configuration, so nothing was changed"; return 1; }
  local k="${p%%=*}" tmp="$QBASE/$RUN/files/new-$(basename "$f")"   # built on the stick: /etc may be read-only
  if [ -n "$PICMD" ]; then
    # one line; drop any older value of the same option, add ours
    if [ -n "$keep" ]; then tr -d '\n' < "$f" | sed 's/ *$//' > "$tmp"
    else tr -d '\n' < "$f" | tr ' ' '\n' | grep -v -E "^${k}(=|\$)" | grep -v '^$' | tr '\n' ' ' | sed 's/ *$//' > "$tmp"; fi
    printf ' %s\n' "$p" >> "$tmp"
  else
    ADD="$p" KEY="$k" KEEP="$keep" awk '
      BEGIN { done = 0; add = ENVIRON["ADD"]; key = ENVIRON["KEY"]; keep = ENVIRON["KEEP"] }
      /^GRUB_CMDLINE_LINUX_DEFAULT=/ && !done {
        v = $0; sub(/^GRUB_CMDLINE_LINUX_DEFAULT=/, "", v)
        q = substr(v, 1, 1); if (q == "\"" || q == "\047") v = substr(v, 2, length(v) - 2)
        n = split(v, w, " "); out = ""
        for (i = 1; i <= n; i++) { t = w[i]; s = t; sub(/=.*/, "", s); if ((keep != "" || s != key) && t != "") out = out (out == "" ? "" : " ") t }
        out = out (out == "" ? "" : " ") add
        print "GRUB_CMDLINE_LINUX_DEFAULT=\"" out "\""; done = 1; next }
      { print }
      END { if (!done) print "GRUB_CMDLINE_LINUX_DEFAULT=\"" add "\"" }' "$f" > "$tmp"
  fi
  if [ ! -s "$tmp" ]; then warn "the start-up configuration could not be edited; nothing was changed"; return 1; fi
  if ! { cat "$tmp" > "$f"; } 2>/dev/null; then warn "the start-up configuration could not be written (read-only?); nothing was changed"; return 1; fi
  if [ -z "$PICMD" ] && ! regen_boot; then 
    warn "the boot menu could not be rebuilt, so this fix can't work here"; do_undo "$RUN" >/dev/null
    if [ -e "$QBASE/$RUN/undone" ]; then note "the start-up settings were put back as they were"; else warn "put the start-up settings back with: bash ScanAndFix/fixers/gadgets/gadgets.sh hw undo $RUN"; fi
    RUN=""; return 1; fi
  if kernel_has "$p"; then fixed "added start-up option $p ($2); it takes effect after a restart"; else warn "start-up option $p did not stick"; return 1; fi
  tip "If the screen or computer behaves worse after restarting: bash ScanAndFix/fixers/gadgets/gadgets.sh hw undo $RUN (or pick 'Advanced options' in the boot menu)."; }

# ------------------------------------------------------------------ logs
klog() {   # kernel messages this boot and last boot (no personal data: kernel lines only)
  [ -n "${HWFIX_KLOG:-}" ] && { cat "$HWFIX_KLOG" 2>/dev/null; return; }     # tests
  if have journalctl; then { journalctl -k -b 0 --no-pager -q 2>/dev/null; journalctl -k -b -1 --no-pager -q 2>/dev/null; } | tail -n 20000
  else dmesg 2>/dev/null; fi; }
cnt() { grep -c -i -E "$1" 2>/dev/null || true; }

# ------------------------------------------------------------------ display
display_check() {
  step "Screen going black or flickering"
  if [ "$OSN" = Darwin ]; then
    local dirs="/Library/Logs/DiagnosticReports $PHOME/Library/Logs/DiagnosticReports"
    local panics=0 gpu=0 ws=0 since
    for d in $dirs; do
      [ -d "$d" ] || continue
      for f in $(find "$d" -maxdepth 2 \( -name '*.panic' -o -name 'panic-full*' -o -name 'Kernel*.ips' \) ! -name '.*' -mtime -30 2>/dev/null); do
        # only the panic message itself counts: every panic report lists the graphics drivers that were loaded
        local ps; ps=$(grep -o -m1 'panic(cpu[^"]*' "$f" 2>/dev/null | head -c 600)
        [ -n "$ps" ] || continue
        panics=$((panics+1))
        if echo "$ps" | grep -q -i -E "GPU|AMDRadeon|NVDA|GeForce|AppleIntelFramebuffer|AGX|IOGPU|IOAccelerator|AppleDisplay|DCP"; then gpu=$((gpu+1))
        elif echo "$ps" | grep -q "checkins from WindowServer"; then ws=$((ws+1)); fi; done
      # crashes and freezes only: macOS also files "used a lot of processor" notes under the same name
      ws=$((ws + $(find "$d" -maxdepth 2 \( -name 'WindowServer*.ips' -o -name 'WindowServer*.crash' -o -name 'WindowServer*watchdog*' \) ! -name '*_resource*' -mtime -30 2>/dev/null | wc -l)))
    done
    note "last 30 days: $panics restart(s) after a crash, $gpu of them in graphics code, $ws screen-system (WindowServer) crash(es)"
    [ $gpu -gt 0 ] && found "the Mac crashed $gpu time(s) inside the graphics chip's software: a sign of a failing graphics chip or driver"
    [ $ws -gt 1 ] && found "the screen system (WindowServer) crashed $ws times: the screen goes black and you're logged out"
    local gs; gs=$(pmset -g 2>/dev/null | awk '/gpuswitch/{print $2}')
    if [ -n "$gs" ]; then
      note "this Mac has two graphics chips; switching mode: $(case $gs in 0) echo 'built-in only';; 1) echo 'separate chip only';; *) echo 'automatic';; esac)"
      if [ $gpu -gt 0 ] && [ "$gs" != 0 ]; then
        tip "Using only the built-in graphics chip avoids the failing one (common on 2010-2013 MacBook Pros)."
        if ask "Switch this Mac to its built-in graphics chip only? (undo puts it back)" 1; then display_fix integrated; fi
      fi
    fi
    if sysctl -n machdep.cpu.brand_string 2>/dev/null | grep -q Intel; then
      tip "Intel Mac: reset NVRAM (hold Option+Command+P+R for 20 s at start-up) and the SMC (shut down; T2 Macs: hold Control+Option+Shift 7 s, add Power 7 s; older laptops: Shift+Control+Option+Power 10 s)."
    else
      tip "Apple silicon Mac: shut down, wait 10 s and start again (that resets what NVRAM/SMC resets did); start in Safe Mode (hold Power, Shift+Continue) to test without add-ons."
    fi
    tip "External screen: try another cable/port and a lower refresh rate (System Settings > Displays)."
    return
  fi
  local L; L=$(klog)
  [ -n "$L" ] || { unseen "the computer's log could not be read, so graphics errors were not checked"; return; }
  # normal start-up lines ("Loading DMUB firmware") and the start-up options themselves (i915.enable_psr=0) are not errors
  L=$(echo "$L" | grep -v -i -E "command line:|dangerous option|loading dmub|dmub hardware initialized|(psr|recovery).*(enabled|disabled|support)")
  local i915h psr amd amdflip nouv xid hang
  i915h=$(echo "$L" | cnt "i915.*(gpu hang|hang on|resetting)")
  psr=$(echo "$L" | cnt "i915.*(psr|fifo underrun|pipe [a-d] underrun|flip_done timed out|atomic update failure)")
  amd=$(echo "$L" | cnt "amdgpu.*(ring .* timeout|gpu reset|gpu recovery|\*error\*)")
  amdflip=$(echo "$L" | cnt "amdgpu.*(flip_done timed out|pageflip|dmub|psr)")
  nouv=$(echo "$L" | cnt "nouveau.*(fifo|timeout|failed|error)")
  xid=$(echo "$L" | cnt "NVRM: Xid")
  note "graphics errors in the kernel log (this and last start): Intel hangs $i915h, Intel screen-refresh $psr, AMD $amd/$amdflip, nouveau $nouv, NVIDIA $xid"
  if [ "$psr" -gt 0 ]; then
    found "Intel graphics reported screen-refresh errors (Panel Self Refresh); a known cause of flicker and black screens"
    ask "Turn off Panel Self Refresh at start-up (i915.enable_psr=0)? (undo puts it back)" 1 && kernel_add "i915.enable_psr=0" "stops Intel panel-self-refresh flicker"
  fi
  [ "$i915h" -gt 0 ] && { found "Intel graphics hung $i915h time(s)"; tip "Update the system (newer kernel and firmware); if it keeps happening: gadgets hw display-fix dc"; }
  if [ "$amdflip" -gt 0 ]; then
    found "AMD graphics reported screen-update timeouts (flicker / black screen)"
    tip "Workarounds: gadgets hw display-fix amd-psr (panel self refresh off), or amd-sg (Ryzen laptops with flicker)"
  fi
  [ "$amd" -gt 0 ] && found "AMD graphics had $amd error(s) or resets: update the system; check the graphics card's power cables and seating"
  [ "$nouv" -gt 0 ] && { found "the open NVIDIA driver (nouveau) had errors"; tip "Install the NVIDIA driver from your distribution's driver tool; to get a picture meanwhile: gadgets hw display-fix nomodeset"; }
  [ "$xid" -gt 0 ] && { found "the NVIDIA driver reported $xid GPU error(s) (Xid)"; tip "Reinstall or roll back the NVIDIA driver with your distribution's driver tool; overheating and loose power cables cause these too."; }
  if have coredumpctl; then
    local cd; cd=$(coredumpctl list --no-pager -q 2>/dev/null | grep -c -E "gnome-shell|Xorg|kwin_wayland|kwin_x11|sway|plasmashell" || true)
    [ "$cd" -gt 1 ] && found "the desktop crashed $cd times (screen goes black, back to log-in)"
  fi
  tip "No picture at all? At the boot menu press 'e' and add nomodeset to the linux line once, to get in and fix the driver."; }

display_fix() {
  case "$1" in
    psr)       kernel_add "i915.enable_psr=0" "stops Intel panel-self-refresh flicker";;
    dc)        kernel_add "i915.enable_dc=0" "keeps Intel graphics out of deep power saving";;
    amd-psr)   kernel_add "amdgpu.dcdebugmask=0x10" "turns off AMD panel self refresh";;
    amd-sg)    kernel_add "amdgpu.sg_display=0" "stops flicker on some Ryzen laptops";;
    nomodeset) ask "nomodeset turns off graphics acceleration (slow, basic screen) until undone. Continue?" 0 && kernel_add "nomodeset" "basic screen without the graphics driver";;
    integrated|auto)
      [ "$OSN" = Darwin ] || { warn "graphics switching is for Macs with two graphics chips"; return 1; }
      local cur; cur=$(pmset -g 2>/dev/null | awk '/gpuswitch/{print $2}')
      [ -n "$cur" ] || { note "this Mac has only one graphics chip"; return 0; }
      isroot || { warn "changing graphics switching needs administrator rights"; return 1; }
      local want=0; [ "$1" = auto ] && want=2
      session || return 1; log_undo pmset gpuswitch "$cur"
      if pmset -a gpuswitch $want >/dev/null 2>&1 && [ "$(pmset -g | awk '/gpuswitch/{print $2}')" = $want ]; then
        fixed "graphics switching set to $([ $want = 0 ] && echo 'built-in chip only' || echo automatic); verified"
      else warn "graphics switching could not be changed"; fi;;
    *) say "  Use: display-fix psr | dc | amd-psr | amd-sg | nomodeset | integrated | auto"; return 1;;
  esac; }

# ------------------------------------------------------------------ memory
ram_check() {
  step "Memory (RAM)"
  if [ "$OSN" = Darwin ]; then
    local n=0 f ps
    for f in $(find /Library/Logs/DiagnosticReports -maxdepth 2 \( -name '*.panic' -o -name 'panic-full*' -o -name 'Kernel*.ips' \) ! -name '.*' -mtime -60 2>/dev/null); do
      ps=$(grep -o -m1 'panic(cpu[^"]*' "$f" 2>/dev/null | head -c 600)
      echo "$ps" | grep -q -i -E "ECC|memory (error|corrupt)|zone.*(corrupt|element modified)|kernel data abort|freed element" && n=$((n+1))
    done
    note "crash restarts mentioning memory in the last 60 days: $n"
    [ "$n" -gt 1 ] && found "several crashes mention memory: test it"
    hint "Test memory: Apple Diagnostics (Apple silicon: hold Power, then Command+D; Intel: hold D at start-up). Intel Macs can also boot the stick's MemTest86+."
    return
  fi
  local ce=0 ue=0 f
  for f in /sys/devices/system/edac/mc/mc*/ce_count; do [ -r "$f" ] && ce=$((ce + $(cat "$f"))); done
  for f in /sys/devices/system/edac/mc/mc*/ue_count; do [ -r "$f" ] && ue=$((ue + $(cat "$f"))); done
  local L; L=$(klog); local mce; mce=$(echo "$L" | cnt "machine check|hardware error|mce: \[hardware error\]|EDAC .* (CE|UE)|memory failure")
  note "memory errors the hardware reported: $ce corrected, $ue uncorrected; machine-check messages: $([ -n "$L" ] && echo "$mce" || echo 'not checked')"
  [ -n "$L" ] || unseen "the computer's log could not be read, so memory errors in it were not checked"
  [ "$ue" -gt 0 ] && found "memory had $ue uncorrectable error(s): replace the memory module(s)"
  [ "$ce" -gt 100 ] && found "memory corrected $ce errors: a module is wearing out"
  [ "$mce" -gt 0 ] && found "the processor reported $mce hardware error(s) (often memory, sometimes the CPU or overheating)"
  if kernel_has "memtest=4" || grep -q -E "memmap=|badram" /proc/cmdline 2>/dev/null; then note "bad memory is already fenced off at start-up"; fi
  hint "Full test: restart, boot this stick and choose MemTest86+; let it run 2 passes. Note the failing addresses."
  hint "Then: gadgets hw ram-fence 0x<address> ... keeps Linux away from those spots until the memory is replaced."; }

ram_fence() {
  [ "$OSN" = Linux ] || { warn "fencing off bad memory works on Linux (Windows: hwfix.ps1); on a Mac, replace or repair the memory"; return 1; }
  case "$(uname -m)" in x86_64|i?86) ;; *) [ -n "$ROOT" ] || { warn "fencing off bad memory only works on Intel and AMD computers; here the memory has to be replaced"; return 1; };; esac
  [ $# -gt 0 ] || { say "  Use: ram-fence 0xADDRESS [0xADDRESS ...]   (addresses from MemTest86+)"; return 1; }
  local a pages="" n=0
  for a in "$@"; do
    a=$(echo "$a" | tr 'A-F' 'a-f' | sed 's/^badram=//' | cut -d, -f1)
    case "$a" in 0x[0-9a-f]*) ;; *) warn "'$a' is not a memory address (use 0x... as MemTest86+ shows it)"; return 1;; esac
    [ ${#a} -le 18 ] || { warn "'$a' is too long to be a memory address"; return 1; }
    local d; d=$(printf '%d' "$a" 2>/dev/null) || { warn "'$a' is not a memory address"; return 1; }
    [ "$d" -ge 1048576 ] || { warn "'$a' is in the first 1 MB, which the computer needs to start, so it can't be fenced off: replace the memory module"; return 1; }
    local pg; pg=$(printf '0x%x' $(( d / 1048576 * 1048576 )))   # fence the whole 1 MB around it
    case " $pages " in *" $pg "*) ;; *) pages="$pages $pg"; n=$((n+1));; esac
  done
  [ $n -le 16 ] || { warn "more than 16 bad areas: the memory module needs replacing, fencing won't be reliable"; return 1; }
  ask "Keep Linux away from $n bad memory area(s) of 1 MB each from the next start? (undo puts it back)" 1 || return 0
  for pg in $pages; do
    # GRUB needs the $ written as \\\$ in /etc/default/grub; the Pi's cmdline.txt takes it as it is
    if [ -n "$PICMD" ]; then kernel_add "memmap=1M\$$pg" "bad memory fenced off" keep
    else kernel_add "memmap=1M\\\\\\\$$pg" "bad memory fenced off" keep; fi
  done
  tip "After restarting, run MemTest86+ again: errors should only appear inside the fenced areas. Replace the memory when you can."; }

# ------------------------------------------------------------------ disks
disk_check() {
  step "Disks"
  if [ "$OSN" = Darwin ]; then
    local d s
    for d in $(diskutil list physical 2>/dev/null | awk '/^\/dev\/disk/{print $1}'); do
      s=$(diskutil info "$d" 2>/dev/null | awk -F: '/SMART Status/{gsub(/^ +/,"",$2);print $2}')
      note "$(basename "$d"): health (SMART) ${s:-not reported}"
      [ "$s" = Failing ] && found "$(basename "$d") reports it is failing: copy it first (gadgets hw clone /dev/$(basename "$d") <file on another disk>), then repair the copy"
    done
    return
  fi
  local L; L=$(klog)
  local io; io=$(echo "$L" | grep -i -E "i/o error, dev|buffer i/o error|medium error|unrecovered read error|failed command: read|uncorrectable error|blk_update_request: (critical medium|i/o)" | grep -v -E "dev (loop|sr|fd)[0-9]" | sed -n 's/.*dev \([a-z0-9]*\).*/\1/p' | sort | uniq -c | sort -rn | head -5)
  if [ -n "$io" ]; then
    local c w
    while read -r c d; do
      # the whole disk behind a partition: sda1 is on sda, nvme0n1p2 on nvme0n1, mmcblk0p1 on mmcblk0
      case "$d" in nvme*|mmcblk*) w="${d%p[0-9]*}";; *) w="${d%%[0-9]*}";; esac
      [ -n "$d" ] && found "disk $d had $c read or write errors: copy it first (gadgets hw clone /dev/$w <image file on another disk>), then repair the copy"
    done <<IOLIST
$io
IOLIST
  elif [ -z "$L" ]; then unseen "the computer's log could not be read, so disk errors were not checked"
  else note "no disk read errors in the kernel log"; fi
  if have smartctl; then
    isroot || unseen "detailed disk health (SMART) needs administrator rights, so it was not checked"
    for d in $(isroot && lsblk -dn -o NAME -e7,11 2>/dev/null); do
      local a; a=$(smartctl -H -A "/dev/$d" 2>/dev/null)
      # only the disk's own verdict: every report has a "WHEN_FAILED" column, and "open failed: Permission denied" isn't a bad disk
      echo "$a" | grep -q -E "overall-health.*FAILED|FAILING_NOW|SMART Health Status:.*FAIL" && found "/dev/$d says it is failing (SMART): copy it now"
      local re; re=$(echo "$a" | awk '$2 ~ /Reallocated_Sector_Ct|Current_Pending_Sector|Offline_Uncorrectable/ && $10+0 > 0 {print $2"="$10}' | tr '\n' ' ')
      [ -n "$re" ] && found "/dev/$d has damaged areas ($re): copy it first"
      local pu; pu=$(echo "$a" | awk -F: '/Percentage Used/{gsub(/[ %]/,"",$2);print $2}')
      [ -n "$pu" ] && [ "$pu" -ge 90 ] 2>/dev/null && found "/dev/$d (SSD) has used $pu% of its rated life"
    done
  else note "detailed health (SMART) needs smartctl, which isn't installed here"; fi
  hint "A failing disk gets worse with every read: copy first (gadgets hw clone), repair the copy (gadgets hw repair-copy), never the original."; }

size_of() {   # bytes of a disk, partition or file
  if [ -b "$1" ]; then
    if have blockdev; then blockdev --getsize64 "$1" 2>/dev/null; else diskutil info -plist "$1" 2>/dev/null | awk '/<key>TotalSize<\/key>/{getline; gsub(/[^0-9]/,""); print; exit}'; fi
  elif [ -c "$1" ] && [ "$OSN" = Darwin ]; then diskutil info -plist "$1" 2>/dev/null | awk '/<key>TotalSize<\/key>/{getline; gsub(/[^0-9]/,""); print; exit}'
  else wc -c < "$1" 2>/dev/null | tr -d ' '; fi; }

clone() {
  local src="$1" dst="$2"
  [ -n "$src" ] && [ -n "$dst" ] || { say "  Use: clone /dev/DISK /path/on/another/disk/copy.img"; return 1; }
  [ -e "$src" ] || { warn "there's no disk called $src"; return 1; }
  isroot || [ -f "$src" ] || { warn "copying a disk needs administrator rights"; return 1; }
  if [ -b "$dst" ] || [ -c "$dst" ]; then
    case " $* " in *" --yes-overwrite-target "*) ;; *) warn "the copy target is a whole disk; everything on it would be replaced. Add --yes-overwrite-target if that is really what you want."; return 1;; esac
  fi
  [ -e "$dst" ] && [ ! -b "$dst" ] && [ ! -c "$dst" ] && [ ! -f "$dst.map" ] && [ ! -f "$dst.unfinished" ] && { warn "$dst already exists; choose a new file name"; return 1; }
  local ddir; ddir=$(dirname "$dst"); [ -d "$ddir" ] || { warn "the folder for the copy doesn't exist"; return 1; }
  # never copy a disk onto itself
  if [ "$OSN" = Linux ] && [ -b "$src" ]; then
    local sdisk ddisk; sdisk=$(lsblk -no PKNAME "$src" 2>/dev/null | head -1); [ -z "$sdisk" ] && sdisk=$(basename "$src")
    ddisk=$(df -P "$ddir" 2>/dev/null | awk 'NR==2{print $1}'); ddisk=$(lsblk -no PKNAME "$ddisk" 2>/dev/null | head -1)
    [ -n "$ddisk" ] && [ "$ddisk" = "$sdisk" ] && { warn "the copy would go onto the failing disk itself; choose another disk"; return 1; }
  fi
  local need free; need=$(size_of "$src"); free=$(df -Pk "$ddir" 2>/dev/null | awk 'NR==2{print $4*1024}')
  [ -n "$need" ] && [ -n "$free" ] && [ ! -b "$dst" ] && [ "$need" -gt "$free" ] && { warn "not enough room for the copy: $((need/1000000)) MB needed, $((free/1000000)) MB free"; return 1; }
  power_check quiet || warn "this computer is on battery: plug in the charger before a long copy"
  say "  copying $(basename "$src") ($((${need:-0}/1000000)) MB) to the image; the original is only read"
  local rc
  [ -f "$dst.map" ] && note "continuing the earlier copy (the map file remembers what is already copied)"
  if have ddrescue && [ -z "${HWFIX_NO_DDRESCUE:-}" ]; then
    ddrescue -n "$src" "$dst" "$dst.map" >/dev/null 2>&1; rc=$?
    [ $rc -eq 0 ] && { ddrescue -d -r3 "$src" "$dst" "$dst.map" >/dev/null 2>&1 || ddrescue -r3 "$src" "$dst" "$dst.map" >/dev/null 2>&1; rc=$?; }
    local bad=0 pos sz st
    while read -r pos sz st; do case "$pos" in 0x*) case "$st" in -|"*"|/) bad=$((bad + sz));; esac;; esac; done < "$dst.map"
    [ "${bad:-0}" -gt 0 ] && warn "$((bad/1024)) KB could not be read even after 3 tries (they are blank in the copy)"
  else
    note "ddrescue isn't here, so a simpler copy is used (unreadable 64 KB blocks become blank)"
    # marks the copy as ours and unfinished: if it is stopped, the same command starts it again instead of refusing
    [ -f "$dst.unfinished" ] && note "starting the earlier unfinished copy again"
    : > "$dst.unfinished"
    dd if="$src" of="$dst" bs=65536 conv=noerror,sync 2>"$dst.log"; rc=$?
    local e; e=$(grep -c -i "error" "$dst.log" 2>/dev/null); e=${e:-0}; rm -f "$dst.log"
    [ "$e" -gt 0 ] && warn "$e block(s) could not be read (blank in the copy)"
    [ "$rc" = 0 ] && rm -f "$dst.unfinished"
  fi
  if [ "$rc" = 0 ] && [ -s "$dst" ]; then
    [ -n "$SUDO_UID" ] && chown "$SUDO_UID:${SUDO_GID:-0}" "$dst" "$dst.map" 2>/dev/null
    fixed "copied to $(basename "$dst") ($(( $(size_of "$dst") / 1000000 )) MB). Now repair the copy: gadgets hw repair-copy $dst"
  else warn "the copy did not finish; run the same command again to continue"; return 1; fi; }

repair_copy() {
  local img="$1"
  [ -f "$img" ] || { say "  Use: repair-copy /path/to/copy.img"; return 1; }
  if [ "$OSN" = Darwin ]; then
    local dev; dev=$(hdiutil attach -nomount -imagekey diskimage-class=CRawDiskImage "$img" 2>/dev/null | awk 'NR==1{print $1}')
    [ -n "$dev" ] || { warn "the copy could not be opened"; return 1; }
    for p in $(diskutil list "$dev" 2>/dev/null | awk '/^ +[0-9]+:/{print $NF}' | grep "s[0-9]"); do
      if diskutil repairVolume "$p" >/dev/null 2>&1; then fixed "repaired the file system $p in the copy"; else note "$p in the copy: not repaired (unsupported or too damaged)"; fi
    done
    hdiutil detach "$dev" >/dev/null 2>&1; return 0
  fi
  isroot || { warn "repairing the copy needs administrator rights"; return 1; }
  local lo; lo=$(losetup -f -P --show "$img" 2>/dev/null) || { warn "the copy could not be opened"; return 1; }
  sleep 1
  local parts; parts=$(lsblk -ln -o NAME "$lo" 2>/dev/null | sed 1d); [ -z "$parts" ] && parts=$(basename "$lo")
  for p in $parts; do
    local fs; fs=$(lsblk -n -o FSTYPE "/dev/$p" 2>/dev/null | head -1); local rc=99
    case "$fs" in
      ext2|ext3|ext4) e2fsck -f -y "/dev/$p" >/dev/null 2>&1; rc=$?; [ $rc -le 1 ] && rc=0;;
      vfat) fsck.fat -a -w "/dev/$p" >/dev/null 2>&1; fsck.fat -n "/dev/$p" >/dev/null 2>&1; rc=$?;;
      exfat) fsck.exfat -y "/dev/$p" >/dev/null 2>&1; fsck.exfat -n "/dev/$p" >/dev/null 2>&1; rc=$?;;
      ntfs) have ntfsfix && { ntfsfix "/dev/$p" >/dev/null 2>&1; rc=$?; };;
      xfs) have xfs_repair && { xfs_repair "/dev/$p" >/dev/null 2>&1; rc=$?; };;
      btrfs) note "$p is btrfs: use 'btrfs restore' to copy files out of it; repairing btrfs needs an expert"; continue;;
      "") continue;;
    esac
    local part="${p#${lo#/dev/}}"; part="${part#p}"; [ -n "$part" ] && part="partition $part" || part="whole copy"
    case $rc in 0) fixed "repaired the ${fs} file system in the copy (${part})";; 99) note "${fs} in the copy: no repair tool here";; *) warn "the ${fs} file system in the copy is too damaged to repair fully; copy files out with PhotoRec / Deep Recovery";; esac
  done
  losetup -d "$lo" 2>/dev/null
  tip "Open the copy to save your files: Linux: sudo mount -o ro,loop <copy> /mnt;  then move the files to a healthy disk."; }

# ------------------------------------------------------------------ battery and power
battery_info() {   # sets ONAC (1/0/""), PCT, HEALTH, CYC
  ONAC=""; PCT=""; HEALTH=""; CYC=""
  if [ "$OSN" = Darwin ]; then
    local b; b=$(pmset -g batt 2>/dev/null)
    echo "$b" | grep -q "AC Power" && ONAC=1; echo "$b" | grep -q "Battery Power" && ONAC=0
    PCT=$(echo "$b" | grep -o '[0-9]*%' | head -1 | tr -d %)
    local sp; sp=$(system_profiler SPPowerDataType 2>/dev/null)
    CYC=$(echo "$sp" | awk -F: '/Cycle Count/{gsub(/ /,"",$2);print $2;exit}')
    HEALTH=$(echo "$sp" | awk -F: '/Maximum Capacity/{gsub(/[ %]/,"",$2);print $2;exit}')
    return
  fi
  local s
  for s in "$ROOT"/sys/class/power_supply/*; do
    [ -r "$s/type" ] || continue
    [ "$(cat "$s/scope" 2>/dev/null)" = Device ] && continue      # the battery of a wireless mouse or keyboard
    case "$(cat "$s/type")" in
      Mains|USB|USB_C|USB_PD) [ "$(cat "$s/online" 2>/dev/null)" = 1 ] && ONAC=1; [ -z "$ONAC" ] && ONAC=0;;
      Battery)
        PCT=$(cat "$s/capacity" 2>/dev/null); CYC=$(cat "$s/cycle_count" 2>/dev/null)
        local full des; full=$(cat "$s/energy_full" 2>/dev/null || cat "$s/charge_full" 2>/dev/null); des=$(cat "$s/energy_full_design" 2>/dev/null || cat "$s/charge_full_design" 2>/dev/null)
        [ -n "$full" ] && [ -n "$des" ] && [ "$des" -gt 0 ] && HEALTH=$((full*100/des))
        [ "$(cat "$s/status" 2>/dev/null)" = Discharging ] && ONAC=0;;
    esac
  done; }

power_check() {
  battery_info
  if [ -z "$PCT" ]; then [ "$1" = quiet ] || note "no battery: this computer runs from mains power"; return 0; fi
  [ "$1" = quiet ] || say "POWER: battery ${PCT}%, $([ "$ONAC" = 1 ] && echo 'charger connected' || echo 'on battery')"
  [ "$ONAC" = 1 ] && return 0
  [ "${PCT:-0}" -ge 50 ] && [ "${HEALTH:-100}" -ge 60 ] && return 0
  [ "$1" = quiet ] || warn "plug in the charger before a long repair: a worn or low battery can switch the computer off halfway"
  return 1; }

battery_check() {
  step "Battery"
  battery_info
  if [ -z "$PCT" ]; then note "no battery (desktop)"; return; fi
  note "charge ${PCT}%, $([ "$ONAC" = 1 ] && echo 'charger connected' || echo 'on battery'); holds ${HEALTH:-?}% of its original capacity${CYC:+ after $CYC charge cycles}"
  [ -n "$HEALTH" ] && [ "$HEALTH" -lt 80 ] && found "the battery is worn (${HEALTH}% of original): it may die suddenly; keep long repairs on the charger and plan a replacement"
  [ -n "$CYC" ] && [ "$CYC" -gt 1000 ] && warn "over 1000 charge cycles: the battery is near the end of its rated life"
  [ "$ONAC" != 1 ] && warn "on battery now: connect the charger before long repairs (gadgets hw power-check)"
  local t; t=$(ls /sys/class/power_supply/BAT*/charge_control_end_threshold 2>/dev/null | head -1)
  if [ -n "$t" ]; then note "this laptop can stop charging early; current limit: $(cat "$t")%"
    tip "Keeping it at 80% when mostly plugged in slows wear: gadgets hw charge-limit 80"
  elif [ "$OSN" = Darwin ]; then tip "System Settings > Battery: keep 'Optimised Battery Charging' on (it holds the charge at 80% while plugged in)."
  else hint "Many laptops have a charge limit in the maker's app or the BIOS ('battery care', 'conservation mode', '80% limit')."; fi
  hint "A swollen battery (case or trackpad pushed up) is dangerous: stop using the laptop on battery and have it replaced."; }

charge_limit() {
  local v="$1" t
  t=$(ls ${ROOT}/sys/class/power_supply/BAT*/charge_control_end_threshold 2>/dev/null | head -1)
  [ -n "$t" ] || { warn "this computer has no charge-limit setting Unbrick can change (try the maker's app or the BIOS)"; return 1; }
  [ "$v" = off ] && v=100
  case "$v" in 5[0-9]|[6-9][0-9]|100) ;; *) say "  Use: charge-limit 60..100 | off"; return 1;; esac
  isroot || [ -n "$ROOT" ] || { warn "needs administrator rights"; return 1; }
  session || return 1; log_undo sysfs "$t" "$(cat "$t")"
  if { echo "$v" > "$t"; } 2>/dev/null && [ "$(cat "$t")" = "$v" ]; then fixed "the battery now stops charging at ${v}% (until the next restart on most laptops)"
  else warn "the laptop refused the charge limit"; fi; }

# ------------------------------------------------------------------ heat
heat() {
  local secs="${1:-20}"; case "$secs" in *[!0-9]*|"") secs=20;; esac; [ "$secs" -gt 600 ] && secs=600
  step "Temperatures for $secs seconds"
  local out=""; qbase >/dev/null 2>&1 && mkdir -p "$STICK/Reports" 2>/dev/null && out="$STICK/Reports/heat-$(date +%Y-%m-%d_%H%M%S).csv"
  [ -n "$out" ] && echo "time,sensor,celsius" > "$out"
  local max=0 maxn="" i=0 t n z
  while [ $i -lt "$secs" ]; do
    [ "$i" -gt 0 ] && sleep 1
    if [ "$OSN" = Darwin ]; then
      if isroot && have powermetrics; then
        t=$(powermetrics --samplers smc -i 1 -n 1 2>/dev/null | awk '/CPU die temperature/{print int($4)}')
        [ -n "$t" ] && { [ -n "$out" ] && echo "$(date +%H:%M:%S),cpu,$t" >> "$out"; [ "$t" -gt "$max" ] && { max=$t; maxn=cpu; }; }
      fi
    else
      for z in /sys/class/thermal/thermal_zone*; do
        [ -r "$z/temp" ] || continue
        t=$(( $(cat "$z/temp" 2>/dev/null || echo 0) / 1000 )); n=$(cat "$z/type" 2>/dev/null)
        [ -n "$out" ] && echo "$(date +%H:%M:%S),$n,$t" >> "$out"
        [ "$t" -gt "$max" ] && [ "$t" -lt 150 ] && { max=$t; maxn=$n; }
      done
    fi
    i=$((i+1))
    [ "$max" -gt 0 ] || break      # no sensor answers here: waiting won't change that
  done
  [ "$max" -gt 0 ] && note "hottest reading: ${max}°C ($maxn)" || note "this computer doesn't report temperatures to Unbrick$([ "$OSN" = Darwin ] && ! isroot && echo ' without administrator rights')"
  if [ -n "$out" ]; then if [ "$max" -gt 0 ]; then note "readings saved to Reports/$(basename "$out")"; else rm -f "$out"; fi; fi
  [ "$max" -ge 90 ] && found "the processor reaches ${max}°C: it is overheating"
  [ "$max" -ge 80 ] && [ "$max" -lt 90 ] && warn "the processor runs hot (${max}°C)"
  local thr=0
  if [ "$OSN" = Darwin ]; then
    local sp; sp=$(pmset -g therm 2>/dev/null | awk -F= '/CPU_Speed_Limit/{gsub(/ /,"",$2);print $2}')
    [ -n "$sp" ] && [ "$sp" -lt 100 ] && { thr=1; found "macOS is slowing the processor to ${sp}% to cool it down"; }
  else
    local c=0; for f in /sys/devices/system/cpu/cpu*/thermal_throttle/core_throttle_count; do [ -r "$f" ] && c=$((c + $(cat "$f"))); done
    # healthy laptops do this in short bursts all day: it only matters when the computer is hot now
    if [ "$c" -gt 100 ] && [ "$max" -ge 80 ]; then thr=1; found "the processor is hot and has slowed itself down $c times to cool off"
    elif [ "$c" -gt 0 ]; then note "the processor has slowed itself down $c times since the computer was switched on (normal under heavy work)"; fi
    if have vcgencmd; then local th; th=$(vcgencmd get_throttled 2>/dev/null | cut -d= -f2)
      case "$th" in 0x0|"") ;; *) [ $(( th & 0x40004 )) -ne 0 ] && found "the Raspberry Pi has slowed down from heat (add a heatsink or fan)";; esac; fi
    local fans=0 spin=0   # an empty fan socket also reads 0, so it only counts when no fan at all turns
    for f in /sys/class/hwmon/hwmon*/fan*_input; do
      [ -r "$f" ] || continue
      fans=$((fans+1)); [ "$(cat "$f" 2>/dev/null)" = 0 ] || spin=1
    done
    [ $fans -gt 0 ] && [ $spin = 0 ] && [ "$max" -ge 80 ] && found "no fan is turning while the computer is hot: check that the fan isn't stuck or unplugged"
  fi
  note "busiest programs right now:"
  if [ "$OSN" = Darwin ]; then ps -Arc -o %cpu=,comm= 2>/dev/null | head -5 | sed 's/^/    /'
  else ps -eo pcpu=,comm= --sort=-pcpu 2>/dev/null | head -5 | sed 's/^/    /'; fi
  if [ "$max" -ge 80 ] || [ $thr = 1 ]; then
    tip "Close or update the busiest program above if it stays near 100%. Clean the air vents and fan (compressed air, computer off); keep laptops off soft surfaces."
    tip "Older computers: the thermal paste between processor and cooler dries out after 5+ years; a repair shop can replace it."
  fi; }

# ------------------------------------------------------------------ clock (CMOS battery)
clock_check() {
  step "Clock (CMOS battery)"
  local now yr; now=$(date +%s); yr=$(date +%Y)
  [ "$yr" -lt 2024 ] && found "the clock says $yr: it was reset. Websites and updates fail with a wrong date"
  local newest="" ref; ref=$(mktemp 2>/dev/null)
  if [ -n "$ref" ]; then
    if [ "$OSN" = Darwin ]; then touch -t "$(date -r $((now + 86400)) +%Y%m%d%H%M)" "$ref" 2>/dev/null; else touch -d "@$((now + 86400))" "$ref" 2>/dev/null; fi
    newest=$(find /var/log -maxdepth 2 -type f -newer "$ref" 2>/dev/null | head -1); rm -f "$ref"
  fi
  [ -n "$newest" ] && found "some log files are dated in the future: the clock went backwards (it was reset at start-up)"
  if [ "$OSN" = Linux ]; then
    if isroot && have hwclock; then
      local rtc; rtc=$(hwclock --get 2>/dev/null || hwclock -r 2>/dev/null)
      if [ -n "$rtc" ]; then local r; r=$(date -d "$rtc" +%s 2>/dev/null)
        if [ -n "$r" ]; then local dd=$(( r > now ? r - now : now - r ))
          note "the computer's battery-backed clock differs from the system clock by ${dd} s"
          [ $dd -gt 86400 ] && found "the battery-backed clock is $((dd/86400)) day(s) off: the CMOS battery is probably flat"; fi; fi
    fi
    local L; L=$(klog); local inv; inv=$(echo "$L" | cnt "rtc.*(invalid|not set|reset|lost)|system clock time unset|clock.*jumped backwards|time has been changed")
    [ "$inv" -gt 0 ] && found "start-up messages say the clock was invalid or reset ($inv time(s))"
  fi
  hint "A flat CMOS battery (a coin cell, often CR2032) makes the PC forget the date and BIOS settings at every power cut. It is cheap to replace; until then keep the PC plugged in and let it set the time from the internet."; }

# ------------------------------------------------------------------ main
cmd="${1:-scan}"; [ $# -gt 0 ] && shift
case "$cmd" in
  scan)        display_check; ram_check; disk_check; battery_check; heat 5; clock_check; closing;;
  display)     display_check; closing;;
  display-fix) display_fix "$@";;
  ram)         ram_check; closing;;
  ram-fence)   ram_fence "$@";;
  disk)        disk_check; closing;;
  clone)       clone "$@";;
  repair-copy) repair_copy "$@";;
  battery)     battery_check; closing;;
  charge-limit) charge_limit "$@";;
  power-check) power_check; exit $?;;
  heat)        heat "$@"; closing;;
  clock)       clock_check; closing;;
  undo)        do_undo "$1";;
  runs)        qbase && ls -1 "$QBASE" 2>/dev/null | tail -20 | sed 's/^/  /';;
  help|-h|--help) sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//';;
  *) say "  Unknown: $cmd. Try: gadgets hw help"; exit 2;;
esac
exit 0
