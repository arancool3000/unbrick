#!/bin/sh
# Unbrick on the Kindle (KUAL extension). Works only on the Kindle's own storage (/mnt/us); never deletes:
# anything it removes is moved to /mnt/us/unbrick/aside/<time>/ and "Put everything back" restores it.
US=${UNBRICK_KINDLE_ROOT:-/mnt/us}; U=$US/unbrick; SNAP=$U/snapshot.txt; LOG=$U/log.txt; mkdir -p "$U/aside"
show() { echo "$*" >> "$LOG"; [ -x /usr/sbin/eips ] && { eips 1 38 "                                                  " >/dev/null 2>&1; eips 1 38 "$*" >/dev/null 2>&1; }; }
# what can break a Kindle: add-ons, start-up hooks, system tweaks. Books are only listed by name and size.
scan() {
  find "$US/extensions" "$US/system" "$US"/*.sh "$US"/*.bin "$US"/*.conf "$US/documents" -type f 2>/dev/null \
    | grep -v -e "^$U/" -e '\.sdr/' | while read -r f; do
      case "$f" in "$US/documents/"*) echo "$f|$(wc -c < "$f")|-";;
        *) echo "$f|$(wc -c < "$f")|$(md5sum "$f" 2>/dev/null | cut -c1-32)";; esac; done | sort
}
case "$1" in
  check)
    free=$(df -k "$US" | awk 'NR==2{print int($4/1024)}'); books=$(find "$US/documents" -type f 2>/dev/null | wc -l)
    zero=$(find "$US/documents" -type f -size 0 2>/dev/null | wc -l)
    show "Unbrick: ${free} MB free, $books books, $zero empty files$( [ "$free" -lt 100 ] && echo ' - storage almost full!')"
    [ -f "$SNAP" ] && show "Snapshot from $(date -r "$SNAP" '+%d %b %H:%M'). 'What changed' compares with it." || show "No snapshot yet: save one while the Kindle works.";;
  snapshot) show "Unbrick: saving a snapshot..."; scan > "$SNAP"; show "Snapshot saved: $(wc -l < "$SNAP") files.";;
  changes|aside)
    [ -f "$SNAP" ] || { show "No snapshot yet, so Unbrick can't tell what changed."; exit 0; }
    scan > "$U/now.txt"
    # changed or new files, ignoring books (they are never moved)
    grep -v -x -F -f "$SNAP" "$U/now.txt" | cut -d'|' -f1 | grep -v "^$US/documents/" > "$U/changed.txt"
    n=$(wc -l < "$U/changed.txt")
    if [ "$1" = changes ]; then show "$n add-on/system file(s) changed since the snapshot (list: unbrick/changed.txt)"; exit 0; fi
    [ "$n" -gt 0 ] || { show "Nothing changed since the snapshot."; exit 0; }
    A="$U/aside/$(date +%Y%m%d-%H%M%S)"; while read -r f; do mkdir -p "$A$(dirname "${f#$US}")"; mv "$f" "$A${f#$US}"; done < "$U/changed.txt"
    show "Moved $n changed file(s) aside. Restart the Kindle. Still broken? 'Put everything back'.";;
  junk)
    A="$U/aside/$(date +%Y%m%d-%H%M%S)"; n=0
    find "$US/documents" -type f \( -size 0 -o -name '*.part' -o -name '*.partial' -o -name '*.tmp' -o -name '*.crdownload' \) 2>/dev/null |
      while read -r f; do mkdir -p "$A$(dirname "${f#$US}")"; mv "$f" "$A${f#$US}"; done
    n=$(find "$A" -type f 2>/dev/null | wc -l); show "Moved $n junk file(s) aside (empty or half-copied).";;
  undo)
    last=$(ls -1 "$U/aside" 2>/dev/null | sort | tail -1); [ -n "$last" ] || { show "Nothing to put back."; exit 0; }
    (cd "$U/aside/$last" && find . -type f) | while read -r f; do mkdir -p "$US/$(dirname "$f")"; mv "$U/aside/$last/$f" "$US/$f"; done
    rm -rf "$U/aside/$last"; show "Put back everything from $last. Restart the Kindle.";;
  *) show "Unbrick: unknown action";;
esac
