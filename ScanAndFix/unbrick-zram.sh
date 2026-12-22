#!/bin/sh
# Compressed memory (zram) for Unbrick's "Stretch the memory".   unbrick-zram.sh start|stop|status
# Pages that would go to the slow disk are squeezed and kept in memory instead. Nothing is written to the disk.
# The compressed store may never take more than half of the real memory. Settings go back on stop.
R=${UNBRICK_ZRAM_RUN:-/run/unbrick-zram}
case "$1" in
start)
  [ -f "$R/id" ] && { echo "already on"; exit 0; }
  if grep -q '^/dev/zram' /proc/swaps; then echo "this computer already uses compressed memory"; exit 3; fi
  if [ "$(cat /sys/module/zswap/parameters/enabled 2>/dev/null)" = Y ]; then echo "this computer already compresses memory (zswap)"; exit 3; fi
  modprobe zram num_devices=0 2>/dev/null
  id=$(cat /sys/class/zram-control/hot_add 2>/dev/null) || { echo "this system has no compressed-memory support (zram)"; exit 4; }
  Z=/sys/block/zram$id; kb=$(awk '/^MemTotal/{print $2}' /proc/meminfo)
  undo() { swapoff "/dev/zram$id" 2>/dev/null; echo 1 >"$Z/reset" 2>/dev/null; echo "$id" >/sys/class/zram-control/hot_remove 2>/dev/null; rm -rf "$R"; }
  # best squeeze first; a kernel can list a method it then can't load, so fall back to the next, and last to its own default
  own=$(sed 's/.*\[\(.*\)\].*/\1/' "$Z/comp_algorithm"); set=
  for a in zstd lz4 "$own"; do
    { echo "$a" >"$Z/comp_algorithm" && echo "${kb}K" >"$Z/disksize"; } 2>/dev/null && { set=1; break; }
  done
  if [ -z "$set" ] || ! { echo "$((kb / 2))K" >"$Z/mem_limit" && mkswap "/dev/zram$id" >/dev/null 2>&1 && { swapon -p 100 "/dev/zram$id" || swapon "/dev/zram$id"; }; } >/dev/null 2>&1; then
    undo; echo "the compressed memory couldn't be set up; nothing was changed"; exit 5; fi
  mkdir -p "$R"
  for k in swappiness page-cluster; do cat "/proc/sys/vm/$k" >"$R/$k" 2>/dev/null; done
  echo 150 >/proc/sys/vm/swappiness 2>/dev/null || echo 100 >/proc/sys/vm/swappiness 2>/dev/null   # squeeze idle pages early (older kernels stop at 100)
  echo 0 >/proc/sys/vm/page-cluster 2>/dev/null                                                  # no read-ahead: this isn't a disk
  echo "$id" >"$R/id"; echo "on";;
stop)
  [ -f "$R/id" ] || { echo "already off"; exit 0; }
  id=$(cat "$R/id")
  if grep -q "^/dev/zram$id " /proc/swaps && ! swapoff "/dev/zram$id" 2>/dev/null; then echo "too much is held in compressed memory to switch it off now; close some programs, or restart"; exit 6; fi
  for k in swappiness page-cluster; do [ -s "$R/$k" ] && cat "$R/$k" >"/proc/sys/vm/$k" 2>/dev/null; done
  echo 1 >"/sys/block/zram$id/reset" 2>/dev/null; echo "$id" >/sys/class/zram-control/hot_remove 2>/dev/null
  rm -rf "$R"; echo "off";;
status) if [ -f "$R/id" ]; then echo on; else echo off; fi;;
*) echo "Use: unbrick-zram.sh start|stop|status"; exit 2;;
esac
