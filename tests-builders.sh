#!/bin/bash
# Tests for the stick builders (build-mac.sh, build.ps1, build-downloads.txt). Run on a Mac:
#   bash tests-builders.sh                 quick checks, nothing is written to any drive
#   IMAGE=1 bash tests-builders.sh         also build a 16 GB stick into a disk image file (needs the downloads,
#                                          about 12 GB free space and 2 minutes) and check it like a real stick
# Lima (optional, for IMAGE=1): VM=rstest SHARE=/Users/me/RepairStick/build  lets Ventoy's own tool read the image.
HERE=$(cd "$(dirname "$0")" && pwd); cd "$HERE" || exit 1
PASS=0; FAIL=0
ok()  { PASS=$((PASS+1)); echo "  ok    $*"; }
bad() { FAIL=$((FAIL+1)); echo "  FAIL  $*"; }
check() { local d=$1; shift; if "$@" >/dev/null 2>&1; then ok "$d"; else bad "$d"; fi; }
T=$(mktemp -d "${TMPDIR:-/tmp}/unbrick-tests.XXXXXX"); trap 'rm -rf "$T"' EXIT

echo "== download list"
# build.sh's own list: run it with a stand-in curl that records each URL and makes a 1-byte file
mkdir -p "$T/bs/bin"; cp build.sh "$T/bs/"; mkdir -p "$T/bs/Tools"
cat > "$T/bs/bin/curl" <<'EOF'
#!/bin/bash
out=""; url=""
while [ $# -gt 0 ]; do case $1 in -o) out=$2; shift;; http*) url=$1;; esac; shift; done
echo "$url" >> "$URLS"; [ -n "$out" ] && printf x > "$out"; exit 0
EOF
printf '#!/bin/sh\nexit 0\n' > "$T/bs/bin/freshclam"; chmod +x "$T/bs/bin/"*
for s in 16 32; do
  : > "$T/urls-$s"
  (cd "$T/bs" && rm -rf downloads && URLS="$T/urls-$s" PATH="$T/bs/bin:$PATH" bash build.sh $s >/dev/null 2>&1)
  awk -v s=$s '$1 ~ /^[0-9]+$/ && $1 <= s && $2 != "optional" {print $5}' build-downloads.txt | sort > "$T/list-$s"
  sort -u "$T/urls-$s" | grep -v 'Unbrick-mac-intel.zip' > "$T/bsl-$s"
  if diff "$T/bsl-$s" "$T/list-$s" > "$T/diff-$s"; then ok "build.sh and build-downloads.txt fetch the same $(wc -l < "$T/list-$s" | tr -d ' ') files for $s GB"
  else bad "build.sh and build-downloads.txt differ for $s GB:"; sed 's/^/          /' "$T/diff-$s"; fi
done
check "every list line has tier, check, 64-hex SHA-256, name, https URL" \
  awk '$1 !~ /^#/ && NF { if (!($1 ~ /^(16|32|64)$/ && $2 ~ /^(pinned|latest|optional)$/ && $3 ~ /^[0-9a-f]{64}$/ && $5 ~ /^https:\/\//)) exit 1 }' build-downloads.txt
check "no two lines share a file name" bash -c "awk '\$1 !~ /^#/ && NF {print \$4}' build-downloads.txt | sort | uniq -d | grep -q . && exit 1 || exit 0"
if [ -d downloads ] || [ -n "${UNBRICK_DOWNLOADS:-}" ]; then
  D=${UNBRICK_DOWNLOADS:-downloads}; n=0; m=0
  while read -r tier chk sha name url; do case $tier in ''|\#*) continue;; esac
    [ -f "$D/$name" ] || continue; n=$((n+1))
    [ "$(shasum -a 256 "$D/$name" | awk '{print $1}')" = "$sha" ] || { m=$((m+1)); echo "          differs: $name ($chk)"; }
  done < build-downloads.txt
  [ $n -gt 0 ] && { [ $m = 0 ] && ok "all $n downloaded files match their SHA-256" || bad "$m of $n downloaded files differ (fine only for 'latest' ones)"; }
fi

echo "== build-mac.sh"
check "bash 3.2 syntax" /bin/bash -n build-mac.sh
# the functions only, nothing runs
fn() { UNBRICK_BUILD_TEST=functions /bin/bash -c ". ./build-mac.sh; $1"; }
# Ventoy's own arithmetic (tool/ventoy_lib.sh format_ventoy_disk_mbr), done independently here
expect() { local n=$1 e=$(( $1 - 65536 - 1 )) p; p=$((e + 1)); [ $((p % 8)) -gt 0 ] && { e=$((e - p % 8)); p=$((e + 1)); }; echo "2048 $e $p"; }
for n in 30433280 60620800 7864320 121012224 30433283 249737216; do
  got=$(fn "layout $n; echo \$P1_START \$P1_END \$P2_START")
  [ "$got" = "$(expect $n)" ] && ok "partition layout for $n sectors matches Ventoy's" || bad "layout $n: $got vs $(expect $n)"
done
pt=$(fn 'printf "$(mbr_entry 128 7 2048 30365696)$(mbr_entry 0 239 30367744 65536)"' | xxd -p | tr -d '\n')
[ "$pt" = "8020210007feffff000800000058cf0100feffffeffeffff0060cf0100000100" ] && ok "MBR partition entries are byte-exact" || bad "MBR entries: $pt"
check "refuses this Mac's own disk" bash -c "! ./build-mac.sh 16 $(diskutil info / | sed -n 's/^ *Part of Whole: *//p') </dev/null"
check "refuses a disk that doesn't exist" bash -c '! ./build-mac.sh 16 disk199 </dev/null'
check "refuses a partition instead of a disk" bash -c '! ./build-mac.sh 16 disk4s1 </dev/null'
check "refuses a wrong size" bash -c '! ./build-mac.sh 20 </dev/null'
out=$(./build-mac.sh 16 disk0 </dev/null 2>&1); echo "$out" | grep -qiE 'traceback|line [0-9]+:|command not found|syntax error' && bad "raw error text shown" || ok "no raw error text when refusing"
img=$(hdiutil attach -imagekey diskimage-class=CRawDiskImage -nomount "$(mkfile -n 5g "$T/r.img" && echo "$T/r.img")" 2>/dev/null | awk '{print $1; exit}')
if [ -n "$img" ]; then
  out=$(./build-mac.sh 16 "${img#/dev/}" </dev/null 2>&1)
  echo "$out" | grep -q "virtual disk" && ok "refuses a disk image unless --allow-disk-image" || bad "disk image not refused: $out"
  hdiutil detach "$img" >/dev/null 2>&1
fi

echo "== build.ps1"
if command -v pwsh >/dev/null 2>&1; then
  check "parses (PowerShell parser)" pwsh -NoProfile -Command '$e=$null;[void][Management.Automation.Language.Parser]::ParseFile("build.ps1",[ref]$null,[ref]$e); if($e){exit 1}'
  # no syntax newer than Windows PowerShell 5.1
  check "no PowerShell 7-only syntax (?? ?. ternary && ||)" bash -c "! grep -nE '\?\?|\?\.|[^&]&&[^&]|\|\| ' build.ps1 | grep -v '^[0-9]*: *#'"
  n=$(pwsh -NoProfile -File build.ps1 -ListDownloads | wc -l | tr -d ' ')
  [ "$n" = "$(awk '$1 !~ /^#/ && NF' build-downloads.txt | wc -l | tr -d ' ')" ] && ok "reads all $n lines of build-downloads.txt" || bad "-ListDownloads gave $n lines"
  D=${UNBRICK_DOWNLOADS:-downloads}
  if [ -f "$D/clamav-1.5.5.linux.x86_64.deb" ]; then
    # .deb + .tar.gz reader against the Mac's own tar
    pwsh -NoProfile -Command "\$env:UNBRICK_BUILD_TEST='functions'; . ./build.ps1; if (-not (Get-DebMember '$D/clamav-1.5.5.linux.x86_64.deb' 'data.tar.gz' '$T/data.tar.gz')) { exit 3 }; Expand-TarGz '$T/data.tar.gz' '$T/ps' @('usr/local/bin/clamscan','usr/local/bin/freshclam','usr/local/lib/*.so.*','usr/local/etc/*')" >/dev/null 2>&1
    mkdir -p "$T/bt"; tar -xOf "$D/clamav-1.5.5.linux.x86_64.deb" data.tar.gz | tar -xzf - -C "$T/bt" ./usr/local/bin/clamscan ./usr/local/bin/freshclam './usr/local/lib/*.so.*' ./usr/local/etc 2>/dev/null
    same=yes
    for f in $(cd "$T/bt" && find usr -type f -o -type l | sort); do cmp -s "$T/ps/$f" "$T/bt/$f" || { same=no; echo "          differs: $f"; }; done
    [ -f "$T/ps/usr/local/lib/libclamav.so.12" ] && [ ! -L "$T/ps/usr/local/lib/libclamav.so.12" ] || same=no
    [ $same = yes ] && ok "Linux scanner unpacked from the .deb byte-identical to tar's, links made real copies" || bad "Linux scanner unpack differs"
  fi
  if [ -f "$D/Unbrick-Mac.zip" ]; then
    pwsh -NoProfile -Command "\$env:UNBRICK_BUILD_TEST='functions'; . ./build.ps1; Expand-Zip '$D/Unbrick-Mac.zip' '$T/z' -Soft" >/dev/null 2>&1
    links=$(zipinfo "$D/Unbrick-Mac.zip" | grep -c '^l'); files=$(zipinfo "$D/Unbrick-Mac.zip" | grep -c '^-')
    got=$(find "$T/z" -type f | wc -l | tr -d ' ')
    [ "$got" = "$files" ] && ok "zip reader: $files files out, $links Unix links skipped (as on the Linux build)" || bad "zip reader gave $got files, expected $files"
  fi
  # CRLF scripts get Unix line endings on the stick
  mkdir -p "$T/crlf/src/ScanAndFix" "$T/crlf/out"; printf '#!/bin/bash\r\necho hi\r\n' > "$T/crlf/src/ScanAndFix/x.sh"; printf 'a\r\nb\r\n' > "$T/crlf/src/x.bat"
  pwsh -NoProfile -Command "\$env:UNBRICK_BUILD_TEST='functions'; . ./build.ps1; \$Here='$T/crlf/src'; Copy-RepoFile 'ScanAndFix/x.sh' '$T/crlf/out'; Copy-RepoFile 'x.bat' '$T/crlf/out'" >/dev/null 2>&1
  [ "$(od -c "$T/crlf/out/ScanAndFix/x.sh" | grep -c '\\r')" = 0 ] && [ "$(od -c "$T/crlf/out/x.bat" | grep -c '\\r')" != 0 ] \
    && ok "shell scripts copied with Unix line endings, .bat left alone" || bad "line-ending fix"
  # hands-free menus: the PowerShell patch must equal install-handsfree.sh's awk (when that branch's files are here)
  HF=ventoy/install-handsfree.sh; [ -f "$HF" ] || { git show ag/handsfree:ventoy/install-handsfree.sh > "$T/hf.sh" 2>/dev/null && HF="$T/hf.sh"; }
  ISO="$D/systemrescue-13.04-amd64.iso"
  if [ -s "$HF" ] && [ -f "$ISO" ]; then
    bsdtar -xOf "$ISO" boot/grub/grubsrcd.cfg > "$T/g.in" 2>/dev/null; bsdtar -xOf "$ISO" sysresccd/boot/syslinux/sysresccd_sys.cfg > "$T/s.in" 2>/dev/null
    P="ar_source=/dev/mapper/VentoyPart ar_nowait"; TT="Unbrick hands-free repair (SystemRescue)"
    eval "$(sed -n '/^patch_grub()/,/^}/p;/^patch_syslinux()/,/^}/p' "$HF")"; PARAMS=$P; TITLE=$TT
    patch_grub "$T/g.in" > "$T/g.sh"; patch_syslinux "$T/s.in" > "$T/s.sh"
    pwsh -NoProfile -Command "\$env:UNBRICK_BUILD_TEST='functions'; . ./build.ps1; [IO.File]::WriteAllText('$T/g.ps', ((Edit-GrubCfg (Get-Content '$T/g.in') '$TT' '$P') -join \"\`n\") + \"\`n\"); [IO.File]::WriteAllText('$T/s.ps', ((Edit-SyslinuxCfg (Get-Content '$T/s.in') '$TT' '$P') -join \"\`n\") + \"\`n\")" >/dev/null 2>&1
    cmp -s "$T/g.sh" "$T/g.ps" && cmp -s "$T/s.sh" "$T/s.ps" && grep -q "$P" "$T/g.ps" \
      && ok "hands-free boot menus patched exactly as install-handsfree.sh does" || bad "hands-free patch differs from install-handsfree.sh"
  fi
else
  echo "  (pwsh not installed: build.ps1 not checked)"
fi

if [ "${IMAGE:-0}" = 1 ]; then
  echo "== full build into a 16 GB disk image"
  IMG="${SHARE:-$T}/unbrick-mac-test.img"; rm -f "$IMG"
  mkfile -n 15581839360 "$IMG" || { bad "no room for the test image"; exit 1; }
  dev=$(hdiutil attach -imagekey diskimage-class=CRawDiskImage -nomount "$IMG" | awk '{print $1; exit}'); dev=${dev#/dev/}
  echo "$dev 16" | ./build-mac.sh 16 "$dev" --allow-disk-image > "$T/build.out" 2>&1
  rc=$?; tail -3 "$T/build.out" | sed 's/^/          /'
  [ $rc = 0 ] && ok "build-mac.sh built the image" || bad "build-mac.sh failed (rc $rc)"
  hdiutil detach "$dev" >/dev/null 2>&1
  dev=$(hdiutil attach -imagekey diskimage-class=CRawDiskImage -nomount -readonly "$IMG" | awk '{print $1; exit}')
  check "partition 2 is VTOYEFI, 32 MB" bash -c "diskutil info ${dev}s2 | grep -q 'Disk Size:.*33554432 Bytes'"
  diskutil mount readOnly "${dev}s1" >/dev/null 2>&1; MP=$(diskutil info "${dev}s1" | sed -n 's/^ *Mount Point: *//p')
  for f in HBCD_PE_x64.iso systemrescue-13.04-amd64.iso rescuezilla-2.6.2-64bit.noble.iso memtest.iso Unbrick.exe stick-size.txt \
           Tools/Windows/clamav/clamscan.exe Tools/Linux/clamav-x86_64/lib/libclamav.so.12 Tools/AI/qwen2.5-1.5b-instruct-q4_k_m.gguf \
           "ScanAndFix/Start Here (Mac).command"; do
    [ -s "$MP/$f" ] && ok "on the stick: $f" || bad "missing on the stick: $f"; done
  n=$(find "$MP" -name '._*' | wc -l | tr -d ' '); [ "$n" = 0 ] && ok "no ._ helper files" || bad "$n ._ helper files left"
  extra=""
  for f in ai-keys.conf .git .gui-url build.sh build-mac.sh build.ps1 build-downloads.txt; do [ -e "$MP/$f" ] && extra="$extra $f"; done
  for f in Reports Learned Quarantine; do [ -n "$(ls -A "$MP/$f" 2>/dev/null | grep -v '^\.keep$')" ] && extra="$extra $f/*"; done
  [ -z "$extra" ] && ok "no personal files or build scripts copied" || bad "should not be on the stick:$extra"
  (cd "$MP" && find . -type f ! -path './.fseventsd/*' ! -name .metadata_never_index | sed 's#^\./##' | sort) > "$T/mac-files"
  if command -v pwsh >/dev/null 2>&1; then
    # build.ps1's payload step, run here into a folder, must lay out exactly the same files
    pwsh -NoProfile -Command "\$env:UNBRICK_BUILD_TEST='functions'; . ./build.ps1; \$DL='${UNBRICK_DOWNLOADS:-$HERE/downloads}'; \$script:Log='$T/ps.log'; New-Item -ItemType Directory -Force -Path '$T/pspay' | Out-Null; Copy-Payload '$T/pspay' 16" > "$T/ps.out" 2>&1
    (cd "$T/pspay" && find . -type f | sed 's#^\./##' | sort) > "$T/ps-files"
    if diff "$T/mac-files" "$T/ps-files" > "$T/pay.diff"; then ok "build.ps1 copies the same $(wc -l < "$T/ps-files" | tr -d ' ') files as build-mac.sh"
    else bad "build.ps1 and build-mac.sh payloads differ:"; head -20 "$T/pay.diff" | sed 's/^/          /'; fi
    bad_sizes=0
    while IFS= read -r f; do [ "$(stat -f %z "$MP/$f")" = "$(stat -f %z "$T/pspay/$f" 2>/dev/null)" ] || { bad_sizes=$((bad_sizes+1)); echo "          size differs: $f"; }; done < "$T/ps-files"
    [ $bad_sizes = 0 ] && ok "and every file has the same size" || bad "$bad_sizes files differ in size"
    rm -rf "$T/pspay"
  fi
  diskutil unmount "${dev}s1" >/dev/null 2>&1; hdiutil detach "$dev" >/dev/null 2>&1
  if [ -n "${VM:-}" ] && [ -n "${SHARE:-}" ]; then
    cp "${UNBRICK_DOWNLOADS:-$HERE/downloads}/ventoy-1.1.19-linux.tar.gz" "$SHARE/vt-test.tar.gz"
    v=$(limactl shell "$VM" -- sudo bash -c "L=\$(losetup -f --show -P -r '$IMG'); d=\$(mktemp -d); tar -xzf '$SHARE/vt-test.tar.gz' -C \$d; (cd \$d/ventoy-1.1.19 && bash ./Ventoy2Disk.sh -l \$L); losetup -d \$L; rm -rf \$d" 2>/dev/null)
    rm -f "$SHARE/vt-test.tar.gz"
    echo "$v" | grep -q "Ventoy Version in Disk: 1.1.19" && ok "Ventoy's own tool recognises the stick (1.1.19, MBR)" || bad "Ventoy's tool doesn't recognise the stick"
  fi
  rm -f "$IMG"
fi

echo ""
echo "$PASS passed, $FAIL failed"
[ $FAIL = 0 ]
