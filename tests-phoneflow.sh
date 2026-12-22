#!/bin/bash
# Tests the phone edition the way a phone makes it: unzip Unbrick-USB.zip like iPhone Files and like Android
# (Files by Google / Samsung My Files), copy it onto a REAL FAT32 disk the three ways people do, and check that:
#   - the boot menu's search (same order as .github/scripts/grub-find-unbrick.cfg) finds the files,
#   - EFI/BOOT/BOOTX64.EFI is at the top when the steps are followed, and stickcheck.py says so (and fixes it if not),
#   - Unbrick.exe / Start Here find ScanAndFix wherever the folder landed, and selfcheck.py says every file matches,
#   - the Mac app survives (it's shipped zipped; an unzipped .app loses its symlinks on a phone),
#   - an exFAT stick is reported as "works inside a running computer, can't start one",
#   - a half-finished download never leaves a stick that looks ready (BOOTX64.EFI is the zip's last file),
#   - a stick that already had an EFI folder (old Windows installer...) is caught, not reported "ready",
#   - the website's download button works with no script, a slow browser or GitHub's API limit.
#
#   bash tests-phoneflow.sh                  build a small test stick from this repo and test it
#   bash tests-phoneflow.sh Unbrick-USB.zip  test a real release zip (CI runs this after zipping)
#
# Real FAT32/exFAT disks come from hdiutil on a Mac, or loop devices with sudo on Linux; without either, the copy
# steps run on a plain folder and the format checks are skipped (it says so).
set -u
SRC="$(cd "$(dirname "$0")" && pwd)"
W=$(mktemp -d "${TMPDIR:-/tmp}/ubphone.XXXXXX")
cleanup() {
  for m in "$W"/vol-*; do [ -d "$m" ] || continue
    if [ "$(uname)" = Darwin ]; then hdiutil detach -quiet "$m" >/dev/null 2>&1 || hdiutil detach -force -quiet "$m" >/dev/null 2>&1
    else sudo -n umount "$m" >/dev/null 2>&1; fi; done
  [ "$(uname)" = Darwin ] || for d in $(cat "$W/loops" 2>/dev/null); do sudo -n losetup -d "$d" >/dev/null 2>&1; done
  rm -rf "$W"; }
trap cleanup EXIT

ZIP="${1:-}"
if [ -z "$ZIP" ]; then
  echo "== Building a small test stick from this repo"
  S="$W/build/Unbrick-USB"; mkdir -p "$S/EFI/BOOT" "$S/Tools/Windows" "$S/Reports" "$S/Quarantine" "$S/Learned"
  cp -R "$SRC/ScanAndFix" "$SRC/Guide" "$S/"; cp "$SRC/README.md" "$SRC/LICENSE" "$S/"
  mkdir -p "$S/brand"; cp "$SRC"/brand/*.svg "$S/brand/"
  printf 'MZ test boot file\n' > "$S/EFI/BOOT/BOOTX64.EFI"; printf 'MZ test app\n' > "$S/Unbrick.exe"
  touch "$S/Reports/.keep" "$S/Quarantine/.keep" "$S/Learned/.keep"
  A="$S/Unbrick.app/Contents"; mkdir -p "$A/MacOS" "$A/Resources/lib" "$A/Frameworks"
  printf '#!/bin/sh\necho app\n' > "$A/MacOS/Unbrick"; chmod +x "$A/MacOS/Unbrick"; printf 'library\n' > "$A/Resources/lib/core.dylib"
  ln -s ../Resources/lib "$A/Frameworks/lib"; ln -s lib/core.dylib "$A/Resources/core.dylib"
  echo "v-test" > "$S/VERSION"
  python3 "$SRC/.github/scripts/usbzip.py" prepare "$S" --need-boot || { echo "FAIL: prepare"; exit 1; }
  python3 "$S/ScanAndFix/selfcheck.py" manifest --stick "$S" >/dev/null || { echo "FAIL: manifest"; exit 1; }
  ZIP="$W/Unbrick-USB.zip"
  python3 "$SRC/.github/scripts/usbzip.py" zip "$S" "$ZIP" || { echo "FAIL: zip"; exit 1; }
fi
[ -f "$ZIP" ] || { echo "There's no zip at $ZIP."; exit 2; }

# ---- real FAT32 / exFAT disks
mkvol() {   # mkvol NAME FS(fat32|exfat) SIZE_MB -> prints the mount point, or nothing if this machine can't
  local m="$W/vol-$1"; mkdir -p "$m"
  if [ "$(uname)" = Darwin ]; then
    local fs="MS-DOS FAT32"; [ "$2" = exfat ] && fs=ExFAT
    hdiutil create -quiet -size "${3}m" -fs "$fs" -volname UNBRICK -layout MBRSPUD "$W/$1.dmg" >/dev/null 2>&1 &&
      hdiutil attach -quiet -nobrowse -mountpoint "$m" "$W/$1.dmg" >/dev/null 2>&1 && { echo "$m"; return; }
  elif sudo -n true 2>/dev/null; then
    truncate -s "${3}M" "$W/$1.img"
    if [ "$2" = exfat ]; then mk="mkfs.exfat -n UNBRICK"; else mk="mkfs.vfat -F 32 -n UNBRICK"; fi
    $mk "$W/$1.img" >/dev/null 2>&1 && d=$(sudo -n losetup -f --show "$W/$1.img") && echo "$d" >> "$W/loops" &&
      sudo -n mount -o uid=$(id -u),gid=$(id -g) "$d" "$m" 2>/dev/null && { echo "$m"; return; }
  fi
  rmdir "$m" 2>/dev/null; echo ""; }

declare -f mkvol > "$W/mkvol.sh"
ZBYTES=$(wc -c < "$ZIP" | tr -d ' ')
UNZ=$(python3 -I -c 'import sys,zipfile; print(sum(i.file_size for i in zipfile.ZipFile(sys.argv[1]).infolist()))' "$ZIP")
VOLMB=$(( (UNZ * 3 / 2) / 1048576 + 64 ))

W="$W" SRC="$SRC" ZIP="$ZIP" VOLMB="$VOLMB" python3 -I - <<'PY'
import os, shutil, stat, subprocess, sys, zipfile, json
W, SRC, ZIP, VOLMB = os.environ["W"], os.environ["SRC"], os.environ["ZIP"], int(os.environ["VOLMB"])
passed = failed = 0
def ok(cond, what):
    global passed, failed
    if cond: passed += 1; print(f"PASS: {what}")
    else: failed += 1; print(f"FAIL: {what}")
def run(*a, **k): return subprocess.run(list(a), capture_output=True, text=True, **k)

def mkvol(name, fs="fat32"):
    r = run("bash", "-c", f'W="{W}"; source "{W}/mkvol.sh"; mkvol {name} {fs} {VOLMB}')
    return r.stdout.strip()

# ---- what a phone does when you tap the zip
def unzip_android(dst):
    """Files by Google / Samsung My Files: plain Java-style unzip; a symlink comes out as a small text file."""
    zipfile.ZipFile(ZIP).extractall(dst)
def unzip_ios(dst):
    """iPhone Files: Apple's own unzip (ditto on a Mac); keeps symlinks inside the phone."""
    os.makedirs(dst, exist_ok=True)
    if shutil.which("ditto"): subprocess.run(["ditto", "-x", "-k", ZIP, dst], check=True)
    else: subprocess.run(["unzip", "-q", ZIP, "-d", dst], check=True)

def copy_tree(src, dst):
    """A phone copying files to a stick: no symlinks survive on FAT32, so copy what they point at (or skip)."""
    os.makedirs(dst, exist_ok=True)
    for n in os.listdir(src):
        a, b = os.path.join(src, n), os.path.join(dst, n)
        if os.path.islink(a) and not os.path.exists(a): continue
        if os.path.isdir(a): copy_tree(a, b)
        else: shutil.copyfile(a, b)

def find_payload(top):
    """The boot menu's search, in grub-find-unbrick.cfg's order."""
    for d in ("", "Unbrick-USB/", "Unbrick-USB/Unbrick-USB/", "Unbrick/", "Unbrick-USB-main/"):
        if os.path.isfile(os.path.join(top, d, "UNBRICK-USB.txt")): return d
    for d in sorted(os.listdir(top)):
        p = os.path.join(top, d)
        if os.path.isfile(os.path.join(p, "UNBRICK-USB.txt")): return d + "/"
    for d in sorted(os.listdir(top)):
        p = os.path.join(top, d)
        if os.path.isdir(p):
            for e in sorted(os.listdir(p)):
                if os.path.isfile(os.path.join(p, e, "UNBRICK-USB.txt")): return f"{d}/{e}/"
    return None

def efi_top(top):
    return os.path.isfile(os.path.join(top, "EFI", "BOOT", "BOOTX64.EFI"))

def finds_stick(payload):
    """gui.py's _find_stick as the packaged Unbrick.exe runs it: from the exe's folder, upwards."""
    src = open(os.path.join(payload, "ScanAndFix", "gui.py")).read()
    fn = src[src.index("def _find_stick"):src.index("STICK = _find_stick()")]
    g = {"os": os, "sys": type("S", (), {"frozen": True, "executable": os.path.join(payload, "Unbrick.exe")})}
    exec(fn, g)
    return os.path.realpath(g["_find_stick"]()) == os.path.realpath(payload)

def stickcheck(payload, *extra):
    r = run(sys.executable, "-I", os.path.join(payload, "ScanAndFix", "stickcheck.py"), *extra, "--json", "--stick", payload)
    try: return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception: return {"ready": None, "raw": r.stdout + r.stderr}

def selfcheck_ok(payload):
    if not os.path.isfile(os.path.join(payload, "MANIFEST.sha256")): return True
    r = run(sys.executable, "-I", os.path.join(payload, "ScanAndFix", "selfcheck.py"), "verify", "--stick", payload)
    if r.returncode != 0: print("   ", r.stdout.strip().replace("\n", "\n    ")[:800])
    return r.returncode == 0

# ---- 1. the zip itself
z = zipfile.ZipFile(ZIP)
names = z.namelist()
HAS_BOOT = "Unbrick-USB/EFI/BOOT/BOOTX64.EFI" in names
if not HAS_BOOT:
    print("NOTE: this zip has NO start-up files (EFI/BOOT/BOOTX64.EFI), so it can't start a dead computer yet; it only")
    print("      works inside a running one. The boot part isn't built yet. Boot checks below expect 'not ready'.")
ok({n.split("/")[0] for n in names} == {"Unbrick-USB"}, "the zip holds exactly one folder, Unbrick-USB/")
ok(not any(stat.S_ISLNK(i.external_attr >> 16) for i in z.infolist()), "the zip has no symlinks")
ok("Unbrick-USB/UNBRICK-USB.txt" in names, "the marker UNBRICK-USB.txt is in the folder")
if HAS_BOOT:
    ok(names[-1] == "Unbrick-USB/EFI/BOOT/BOOTX64.EFI", "BOOTX64.EFI is the zip's very last file (half-finished downloads can't look ready)")
ok(not any(n.endswith(".app/") or ".app/" in n for n in names), "no unzipped Mac app (phones break its symlinks)")
r = run(sys.executable, "-I", os.path.join(SRC, ".github/scripts/usbzip.py"), "check", ZIP, *(["--need-boot"] if HAS_BOOT else []))
ok(r.returncode == 0, "usbzip.py check passes"); print("   ", r.stdout.strip())

# the Mac app, unzipped on a Mac from the stick, still has working symlinks
mz = [n for n in names if n.endswith("-Mac.zip")]
if mz:
    t = os.path.join(W, "macapp"); os.makedirs(t)
    with open(os.path.join(t, "m.zip"), "wb") as f: f.write(z.read(mz[0]))
    if shutil.which("ditto"): run("ditto", "-x", "-k", os.path.join(t, "m.zip"), t)
    else: run("unzip", "-q", os.path.join(t, "m.zip"), "-d", t)
    links = [os.path.join(d, n) for d, ds, fs in os.walk(t) for n in ds + fs if os.path.islink(os.path.join(d, n))]
    ok(links and all(os.path.exists(l) for l in links), f"{mz[0]} unpacks to an app with working links ({len(links)})")
    # and the same app unzipped by an Android phone would have been broken: proof the packing is needed
    t2 = os.path.join(W, "macapp-android"); zipfile.ZipFile(os.path.join(t, "m.zip")).extractall(t2)
    broken = [os.path.join(d, n) for d, ds, fs in os.walk(t2) for n in fs
              if os.path.getsize(os.path.join(d, n)) < 200 and any(os.path.relpath(os.path.join(d, n), t2) == os.path.relpath(l, t) for l in links)]
    ok(len(broken) == len(links), "(control) Android-style unzip turns each of those links into a text file")

# ---- 2. bad zips are refused
def mkzip(path, files):
    with zipfile.ZipFile(path, "w") as zz:
        for n, data in files.items():
            if n.startswith("LINK:"):
                zi = zipfile.ZipInfo(n[5:]); zi.create_system = 3; zi.external_attr = (stat.S_IFLNK | 0o777) << 16; zz.writestr(zi, data)
            else: zz.writestr(n, data)
import hashlib
good_marker = "Unbrick\r\nStart-up file fingerprint: sha256 " + hashlib.sha256(b"x").hexdigest() + "\r\n"
base = {"Unbrick-USB/UNBRICK-USB.txt": good_marker, "Unbrick-USB/ScanAndFix/a.sh": "x", "Unbrick-USB/EFI/BOOT/BOOTX64.EFI": "x"}
p = os.path.join(W, "good.zip"); mkzip(p, base)
r = run(sys.executable, "-I", os.path.join(SRC, ".github/scripts/usbzip.py"), "check", p, "--need-boot")
ok(r.returncode == 0, "(control) a small correct zip passes the check, so the refusals below are for their own reason")
for label, files in [
    ("a marker naming a different start-up file", {**base, "Unbrick-USB/UNBRICK-USB.txt": good_marker.replace("sha256 ", "sha256 0")[:-3] + "\r\n"}),
    ("files spilled at the top (no folder)", {k[len("Unbrick-USB/"):]: v for k, v in base.items()}),
    ("a symlink", {**base, "LINK:Unbrick-USB/Tools/l": "a.sh"}),
    ("a name FAT32 can't store", {**base, "Unbrick-USB/Tools/a:b.txt": "x"}),
    ("two names differing only in capitals", {**base, "Unbrick-USB/Tools/A.txt": "x", "Unbrick-USB/Tools/a.txt": "y"}),
    ("no boot file", {k: v for k, v in base.items() if "EFI" not in k}),
    ("no marker", {k: v for k, v in base.items() if "UNBRICK" not in k}),
]:
    p = os.path.join(W, "bad.zip"); mkzip(p, files)
    r = run(sys.executable, "-I", os.path.join(SRC, ".github/scripts/usbzip.py"), "check", p, "--need-boot")
    ok(r.returncode == 1 and "Problem:" in r.stdout and "Traceback" not in r.stdout + r.stderr, f"refuses a zip with {label}")
# a half-finished download
part = os.path.join(W, "half.zip")
with open(ZIP, "rb") as f, open(part, "wb") as g: g.write(f.read(max(1, os.path.getsize(ZIP) // 2)))
r = run(sys.executable, "-I", os.path.join(SRC, ".github/scripts/usbzip.py"), "check", part)
ok(r.returncode == 1 and "half-finished" in r.stdout and "Traceback" not in r.stdout + r.stderr,
   "a half-finished download is refused in plain English")
if HAS_BOOT:
    # A phone that extracts while it reads (local headers, no central directory) gets every file that finished.
    infos = sorted(z.infolist(), key=lambda i: i.header_offset)
    ends = [i2.header_offset for i2 in infos[1:]] + [z.start_dir]
    bad = []
    for frac in (0.1, 0.5, 0.9, 0.999):
        cut = int(z.start_dir * frac)
        done = {i.filename for i, e in zip(infos, ends) if e <= cut}
        if "Unbrick-USB/EFI/BOOT/BOOTX64.EFI" in done and len(done) < len(infos): bad.append(frac)
    ok(not bad, "a half-extracted download never has the start-up file without everything else")
sys.path.insert(0, os.path.join(SRC, ".github/scripts")); import usbzip
pr, _ = usbzip.problems_in([("UNBRICK-USB.txt", 1, False), ("EFI/BOOT/BOOTX64.EFI", 1, False), ("ScanAndFix/a", 1, False), ("big.iso", 4 << 30, False)], True)
ok(any("4 GB" in p for p in pr), "refuses a file of 4 GB or more")

# ---- 3. unzip like each phone, copy like people do, onto a real FAT32 disk
fat_ok = None
cases = [  # (phone, unzip, wraps in an extra folder?, how the person copies, boots as-is?)
    ("iPhone", unzip_ios, False, "contents", True),
    ("iPhone", unzip_ios, False, "folder", False),
    ("iPhone", unzip_ios, False, "folder+move-efi", True),
    ("Android", unzip_android, False, "contents", True),
    ("Android", unzip_android, True, "contents", True),     # an app that wraps: they open two folders, copy what's inside
    ("Android", unzip_android, True, "folder", False),
    ("Android", unzip_android, True, "folder+move-efi", True),
]
for i, (phone, unzip, wrap, how, boots) in enumerate(cases):
    if not HAS_BOOT:
        if how == "folder+move-efi": continue
        boots = False
    label = f"{phone}{' (extra folder)' if wrap else ''}, copied as {how}"
    dl = os.path.join(W, f"dl{i}"); dst = os.path.join(dl, "Unbrick-USB") if wrap else dl
    unzip(dst)
    folder = os.path.join(dl, "Unbrick-USB")
    inner = os.path.join(folder, "Unbrick-USB") if wrap else folder
    vol = mkvol(f"fat{i}")
    if not vol:
        vol = os.path.join(W, f"plain{i}"); os.makedirs(vol); fat_ok = False
    elif fat_ok is None: fat_ok = True
    if how == "contents": copy_tree(inner, vol)
    else: copy_tree(folder, os.path.join(vol, "Unbrick-USB"))
    if how == "folder+move-efi":
        efi = [os.path.join(d, "EFI") for d, ds, fs in os.walk(vol) if "EFI" in ds][0]
        shutil.move(efi, os.path.join(vol, "EFI"))
        boots = False       # the start menu needs unbrick/ at the top too (rescue/grub.cfg), so EFI alone is not enough
    sub = find_payload(vol)
    payload = os.path.join(vol, sub) if sub is not None else None
    ok(sub is not None, f"{label}: the boot menu finds the files ({'top' if sub == '' else sub})")
    if payload is None: continue
    top = boots or how == "folder+move-efi"
    ok(efi_top(vol) == top, f"{label}: EFI at the top of the stick = {top}")
    ok(finds_stick(payload), f"{label}: Unbrick.exe finds its ScanAndFix folder")
    ok(selfcheck_ok(payload), f"{label}: selfcheck.py says every file matches")
    if fat_ok:
        res = stickcheck(payload)
        ok(res.get("filesystem") in ("fat32", "fat"), f"{label}: stickcheck sees FAT32 ({res.get('filesystem')})")
        ok(res.get("ready") == boots, f"{label}: stickcheck says ready={boots}")
        if not HAS_BOOT:
            ok(res.get("efi") == "" and not res.get("fixable"), f"{label}: stickcheck says the start-up files aren't there")
        elif not boots:
            ok(res.get("fixable") is True, f"{label}: stickcheck offers to move the files to the top")
            res = stickcheck(payload, "fix", "--yes")
            ok(res.get("ready") is True and efi_top(vol), f"{label}: after 'stickcheck fix' the stick can start a PC")
            ok(find_payload(vol) == "", f"{label}: the files are at the top after the fix")

# ---- 4. a stick that already had an EFI folder (an old Windows installer, another rescue tool)
def copy_tree_existing(src, dst, mode):
    """Copy onto a stick that has files already. mode 'skip': Android's Skip; 'keep-both': iPhone's 'EFI 2'."""
    os.makedirs(dst, exist_ok=True)
    for n in os.listdir(src):
        a, b = os.path.join(src, n), os.path.join(dst, n)
        if os.path.exists(b) and mode == "keep-both" and dst != src and os.path.isdir(a) and n == "EFI":
            b = os.path.join(dst, "EFI 2")
        if os.path.isdir(a): copy_tree_existing(a, b, mode)
        elif not os.path.exists(b): shutil.copyfile(a, b)
if HAS_BOOT and fat_ok:
    for mode, key, words in (("skip", "foreign_efi", "isn't Unbrick's"), ("keep-both", "extra_efi", "second EFI folder")):
        vol = mkvol(f"old-{mode}")
        if not vol: continue
        os.makedirs(os.path.join(vol, "EFI", "BOOT")); open(os.path.join(vol, "EFI", "BOOT", "BOOTX64.EFI"), "wb").write(b"MZ windows installer")
        dl = os.path.join(W, f"dlo-{mode}"); unzip_android(dl); copy_tree_existing(os.path.join(dl, "Unbrick-USB"), vol, mode)
        res = stickcheck(vol)
        ok(res.get("ready") is False and res.get(key), f"stick with an old EFI folder ({mode}): not called ready ({key})")
        r = run(sys.executable, "-I", os.path.join(vol, "ScanAndFix", "stickcheck.py"), "fix", "--yes", "--stick", vol)
        ok(r.returncode == 1 and words in r.stdout and "delete every EFI folder" in r.stdout and "Traceback" not in r.stdout + r.stderr,
           f"stick with an old EFI folder ({mode}): plain-English fix, nothing moved")
        ok(open(os.path.join(vol, "EFI", "BOOT", "BOOTX64.EFI"), "rb").read() == b"MZ windows installer",
           f"stick with an old EFI folder ({mode}): the other tool's files are left alone")

# files left on the computer's own disk: never "erase the stick"
own = os.path.join(W, "dl0", "Unbrick-USB")
if os.path.isdir(own):
    r = run(sys.executable, "-I", os.path.join(own, "ScanAndFix", "stickcheck.py"), "check", "--stick", own)
    ok(r.returncode == 1 and "own disk" in r.stdout and "erase" not in r.stdout.lower(),
       "files on the computer's own disk: told to use a USB stick, never to erase anything")

# ---- 5. the website: the download works without scripts, on a slow browser, and past GitHub's API limit
html = open(os.path.join(SRC, "docs", "index.html"), encoding="utf-8").read()
import re as _re
m = _re.search(r'<a class="dl" id="dl" href="([^"]+)"', html)
ok(m and m.group(1) == "https://github.com/arancool3000/unbrick/releases/latest/download/Unbrick-USB.zip",
   "website: the button downloads the zip directly even if its script never runs")
ok(not _re.search(r'<script[^>]+src=|<link[^>]+stylesheet|@import|fonts\.googleapis', html), "website: no outside scripts, styles or fonts")
ok(len(html.encode()) < 40000, f"website: small for a slow phone ({len(html.encode()) // 1024} KB)")
for word, what in (("BitLocker", "the BitLocker warning around Secure Boot"), ("T2", "the 2018-2020 Intel Mac step"),
                   ("still zipped", "what to do if the zip itself was copied"), ("installer", "the warning about sticks used for something else")):
    ok(word in html, f"website: has {what}")

# ---- 6. exFAT: works inside a running computer, can't start one
vol = mkvol("exfat", "exfat")
if vol:
    dl = os.path.join(W, "dlx"); unzip_android(dl); copy_tree(os.path.join(dl, "Unbrick-USB"), vol)
    res = stickcheck(vol)
    ok(res.get("filesystem") == "exfat" and res.get("ready") is False and not res.get("fixable"),
       "exFAT stick: stickcheck says it can't start a PC and can't be fixed by moving files")
    r = run(sys.executable, "-I", os.path.join(vol, "ScanAndFix", "stickcheck.py"), "check", "--stick", vol)
    ok(r.returncode == 1 and "FAT32" in r.stdout and "Traceback" not in r.stdout + r.stderr, "exFAT stick: plain-English explanation")
    print("   ", r.stdout.strip().replace("\n", "\n    "))
    ok(finds_stick(vol) and selfcheck_ok(vol), "exFAT stick: the app and selfcheck still work from it")
if not fat_ok: print("NOTE: no FAT32 disk could be made here (needs a Mac, or Linux with sudo); format checks skipped.")

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
PY
rc=$?
echo "Download: $(( ZBYTES / 1048576 )) MB; unzipped: $(( UNZ / 1048576 )) MB."
exit $rc
