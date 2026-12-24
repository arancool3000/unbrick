#!/usr/bin/env python3
"""Unbrick boot doctor: "the computer won't start", traced stage by stage, then fixed. Runs from the stick's
rescue system (Linux) on the broken computer's disks.

Starting a computer is a relay; each runner hands over to the next, and the doctor checks them in order:
  1 firmware list   the computer's own list of what to start (UEFI boot entries, the boot order)
  2 EFI partition   the small start-up partition: is it there, readable, and does it hold the loaders?
  3 boot loader     GRUB (or Windows Boot Manager): its settings exist and point at the right disk and files
  4 kernel          the Linux kernel and its start-up bundle (initramfs): present, complete, matching drivers
  5 root disk       the main file system and the list of disks to open (fstab) refer to disks that exist
  6 services        the log of the last failed start: the first thing that failed, and why it stopped
Raspberry Pi SD cards get their own stages (boot files, config.txt, cmdline.txt, root=PARTUUID).
Windows' start-up files are checked here and repaired by winrecover.sh.

  python3 bootdoctor.py [doctor] [--disk /dev/sdX]     MODE=scan explains only; MODE=auto also fixes
  python3 bootdoctor.py undo                           puts back everything the last fix changed

Every change is backed up first (Undo/bootdoctor/<time>/ on the stick). Reinstalling GRUB asks for the disk's
name to be typed (or BOOTDOCTOR_CONFIRM=<name>). The stick and the system running now are never changed.
"""
import os, sys, re, json, subprocess, platform, time, shutil, glob, gzip, lzma, zlib, tarfile, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
STICK = os.environ.get("UNBRICK_STICK") or os.environ.get("STICK") or os.path.dirname(HERE)
MODE = (os.environ.get("MODE") or "scan").lower()
STAMP = time.strftime("%Y%m%d-%H%M%S")
LOG = os.path.join(STICK, "Reports", "details", "bootdoctor.log")
UNDO_ROOT = os.path.join(STICK, "Undo", "bootdoctor")
MNT = "/mnt/unbrick-boot"
ESP_TYPES = ("c12a7328-f81f-11d2-ba4b-00a0c93ec93b", "0xef", "ef")
LINUX_FS = ("ext4", "ext3", "ext2", "xfs", "btrfs", "f2fs")
ARCH_EFI = {"x86_64": "x64", "aarch64": "aa64", "i686": "ia32", "i386": "ia32", "armv7l": "arm", "riscv64": "riscv64"}
GRUB_TARGET = {"x86_64": "x86_64-efi", "aarch64": "arm64-efi", "i686": "i386-efi", "i386": "i386-efi", "riscv64": "riscv64-efi"}
ELF_MACHINE = {0x3e: "x86_64", 0xb7: "aarch64", 0x03: "i386", 0x28: "armv7l", 0xf3: "riscv64"}

for d in (os.path.dirname(LOG), UNDO_ROOT):
    try: os.makedirs(d, exist_ok=True)
    except OSError: LOG = "/tmp/unbrick-bootdoctor.log"; UNDO_ROOT = "/tmp/unbrick-undo/bootdoctor"; os.makedirs(UNDO_ROOT, exist_ok=True)

BRIEF = False   # the check after a fix repeats every step: then only problems and fixes are shown
def say(s=""):
    if BRIEF and s.lstrip().startswith(("ok:", "skipped:", "note:", "(How it works", "[")): return
    print(s, flush=True)
def log(s):
    try:
        with open(LOG, "a", errors="replace") as f: f.write(time.strftime("%F %T ") + str(s).rstrip() + "\n")
    except OSError: pass
def run(cmd, t=120, env=None):
    log("$ " + " ".join(cmd))
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace", env={**os.environ, **(env or {})})
        if p.stdout.strip() or p.stderr.strip(): log((p.stdout + p.stderr)[-4000:])
        return p.returncode, p.stdout
    except Exception as e: log(f"  failed: {e}"); return 127, ""
def have(tool): return shutil.which(tool) is not None
def fixed(s): say(f"  {time.strftime('%H:%M:%S')} FIXED {s}")
def how(s): say(f"  (How it works: {s})")
def readf(p, n=None):
    try:
        with open(p, "rb") as f: return f.read(n) if n else f.read()
    except OSError: return None
def text(p):
    b = readf(p); return b.decode("utf-8", "replace") if b is not None else None
def edit_text(p):
    """Like text(), but every byte (an old accent in a comment, say) survives being written back with put_text()."""
    b = readf(p); return b.decode("utf-8", "surrogateescape") if b is not None else None
def put_text(p, t):
    with open(p, "w", encoding="utf-8", errors="surrogateescape", newline="") as f: f.write(t); f.flush(); os.fsync(f.fileno())
def ifind(base, rel):
    """Case-insensitive path lookup (FAT doesn't care about case, firmware paths are written any old way)."""
    cur = base
    for part in [x for x in re.split(r"[\\/]+", rel) if x]:
        try: hit = next((e for e in os.listdir(cur) if e.lower() == part.lower()), None)
        except OSError: return None
        if hit is None: return None
        cur = os.path.join(cur, hit)
    return cur

# ---------------------------------------------------------------- disks
def lsblk():
    rc, o = run(["lsblk", "-J", "-b", "-p", "-o", "NAME,PKNAME,TYPE,FSTYPE,PARTTYPE,PARTUUID,UUID,LABEL,PARTLABEL,MOUNTPOINT,SIZE,TRAN,RM"])
    try: tree = json.loads(o)["blockdevices"]
    except Exception: return []
    out = []
    def walk(nodes, parent=None):
        for n in nodes:
            raw = n.get("uuid")   # FAT and NTFS IDs are written in capitals, and /etc/fstab only finds them written that way
            n = {k: (v.lower() if isinstance(v, str) and k in ("parttype", "partuuid", "uuid") else v) for k, v in n.items()}
            n["uuid_raw"] = raw
            if not n.get("pkname") and parent: n["pkname"] = parent
            out.append(n); walk(n.get("children") or [], n["name"])
    walk(tree)
    for n in out:   # udev can be slow to fill in a newly attached disk; ask the disk itself
        if not n.get("fstype") and n.get("type") in ("part", "loop", "disk") and not n.get("children"):
            rc, o = run(["blkid", "-p", "-o", "export", n["name"]], 15)
            if "TYPE=" not in o and n.get("type") == "part":   # retry once: a disk that was just attached can still be busy
                run(["udevadm", "settle", "-t", "5"], 10); time.sleep(1); rc, o = run(["blkid", "-p", "-o", "export", n["name"]], 15)
            kv = dict(l.split("=", 1) for l in o.splitlines() if "=" in l)
            if kv.get("TYPE"):
                n["fstype"] = kv["TYPE"]; n["uuid_raw"] = n.get("uuid_raw") or kv.get("UUID"); n["uuid"] = n.get("uuid") or kv.get("UUID", "").lower() or None
                n["label"] = n.get("label") or kv.get("LABEL")
                n["partuuid"] = n.get("partuuid") or kv.get("PART_ENTRY_UUID", "").lower() or None
                n["parttype"] = n.get("parttype") or kv.get("PART_ENTRY_TYPE", "").lower() or None
    return out

def disk_of(dev, devs):
    n = next((d for d in devs if d["name"] == dev), None)
    while n and n.get("type") not in ("disk", "loop") and n.get("pkname"):
        n = next((d for d in devs if d["name"] == n["pkname"]), None)
    return n["name"] if n else None

def disks_of(dev, devs):
    """Every disk under dev (a system on LVM or RAID can sit on several)."""
    out, todo, seen = set(), [dev], set()
    while todo:
        cur = todo.pop()
        if cur in seen: continue
        seen.add(cur)
        for n in (d for d in devs if d["name"] == cur):
            if n.get("type") in ("disk", "loop"): out.add(cur)
            elif n.get("pkname"): todo.append(n["pkname"])
    return out

def removable(disk, devs):
    n = next((d for d in devs if d["name"] == disk), {})
    return n.get("tran") == "usb" or str(n.get("rm")).lower() in ("1", "true")

def protected(devs):
    """Disks never written to: the stick, the system running now, and the rescue system's own medium."""
    out = {}
    for path, why in ((STICK, "the Unbrick stick"), ("/", "the system running now"), ("/run/live/medium", "the rescue system"),
                      ("/run/archiso/bootmnt", "the rescue system"), ("/cdrom", "the rescue system")):
        rc, src = run(["findmnt", "-n", "-o", "SOURCE", "-T", path], 10)
        src = re.sub(r"\[.*\]$", "", src.strip())
        if src.startswith("/dev/"):
            for d in disks_of(os.path.realpath(src), devs) or disks_of(src, devs): out.setdefault(d, why)
    for p in devs:   # the stick itself when it was copied into memory, or a second Unbrick stick: known by its files, not its name
        if p.get("fstype") not in ("vfat", "exfat") or not removable(disk_of(p["name"], devs), devs) or disk_of(p["name"], devs) in out: continue
        mp = M.get(p["name"])
        if mp and any(os.path.exists(os.path.join(mp, f)) for f in ("unbrick/unbrick-stick.txt", "UNBRICK-USB.txt", "ScanAndFix/bootdoctor.py", "System files/ScanAndFix")):
            out[disk_of(p["name"], devs)] = "an Unbrick stick"
    return out

def resolve(spec, devs, disk=None):
    """fstab / cmdline style device name -> partition, or None. ('unknown' when it can't be checked from here.)
    A cloned disk has the same IDs as the original: the partition on 'disk' (the system being repaired) comes first."""
    spec = spec.strip().strip('"')
    m = re.match(r"(UUID|PARTUUID|LABEL|PARTLABEL)=(.+)", spec, re.I)
    if not m and spec.startswith("/dev/disk/by-"):
        kind = spec.split("/")[3][3:]
        if kind not in ("uuid", "partuuid", "label", "partlabel") or spec.count("/") < 4: return "unknown"
        val = spec.split("/", 4)[4]
        m = re.match(r"(.+)=(.+)", f"{ {'uuid': 'UUID', 'partuuid': 'PARTUUID', 'label': 'LABEL', 'partlabel': 'PARTLABEL'}.get(kind, '?')}={val}")
    if m:
        k, v = m.group(1).upper(), m.group(2)
        key = {"UUID": "uuid", "PARTUUID": "partuuid", "LABEL": "label", "PARTLABEL": "partlabel"}[k]
        if key in ("uuid", "partuuid"): v = v.lower()
        hits = [d for d in devs if (d.get(key) or "") == v]
        return next((d for d in hits if disk and disk in disks_of(d["name"], devs)), hits[0] if hits else None)
    return "unknown"

class Mounts:
    def __init__(self): self.mine = {}; self.known = []
    def again(self):
        """Mount everything found earlier again at the same place (after another tool unmounted it)."""
        for p in self.known:
            mp = self.get(p["name"]); p["mp"] = mp or p["mp"]
    def get(self, dev, rw=False, fstype=None):
        devs = lsblk(); n = next((d for d in devs if d["name"] == dev), {})
        mp = n.get("mountpoint")
        if mp and mp.startswith("[") : mp = None
        if not mp:
            mp = os.path.join(MNT, os.path.basename(dev)); os.makedirs(mp, exist_ok=True)
            opt = "rw" if rw else "ro"
            if n.get("fstype") == "xfs" and not rw: opt += ",norecovery"   # looking must not write, not even the journal
            if (fstype or n.get("fstype")) in ("ext4", "ext3"): opt += ",noload" if not rw else ""
            cmd = ["mount", "-o", opt, dev, mp]
            if (fstype or n.get("fstype")) == "ntfs" and have("ntfs-3g"): cmd = ["ntfs-3g", "-o", "ro", dev, mp]
            rc, _ = run(cmd, 60)
            if rc != 0: return None
            self.mine[dev] = mp
        elif rw:
            if dev not in self.mine and not os.access(mp, os.W_OK): pass
            run(["mount", "-o", "remount,rw", mp], 30)
        return mp
    def rw(self, dev):
        mp = self.get(dev)
        if mp is None: return None
        if dev in self.mine:
            rc, _ = run(["mount", "-o", "remount,rw", mp], 30)
            if rc != 0:   # ext4 mounted with noload can't go rw; remount fresh
                run(["umount", mp]); rc, _ = run(["mount", "-o", "rw", dev, mp], 60)
                if rc != 0: return None
        return mp
    def done(self):
        for dev, mp in sorted(self.mine.items(), key=lambda x: -len(x[1])):
            run(["umount", mp], 60)
            if os.path.ismount(mp): run(["umount", "-l", mp])
        self.mine = {}

M = Mounts()

# ---------------------------------------------------------------- undo log
class Undo:
    def __init__(self): self.dir = None; self.items = []
    def _open(self):
        if not self.dir:
            self.dir = os.path.join(UNDO_ROOT, STAMP); os.makedirs(os.path.join(self.dir, "files"), exist_ok=True)
    def _save(self):
        with open(os.path.join(self.dir, "manifest.json"), "w") as f: json.dump(self.items, f, indent=1)
    def file(self, part, mp, path):
        """Save a copy of one file before changing it. part = partition dict, path = absolute path under mp."""
        self._open(); rel = os.path.relpath(path, mp); n = f"files/{len(self.items)}"
        existed = os.path.exists(path)
        if existed: shutil.copy2(path, os.path.join(self.dir, n))
        self.items.append({"kind": "file", "uuid": part.get("uuid"), "partuuid": part.get("partuuid"), "rel": rel, "saved": n, "existed": existed})
        self._save()
    def tree(self, part, mp, path):
        """Save a whole folder (as a tar) before changing it."""
        self._open(); rel = os.path.relpath(path, mp); n = f"files/{len(self.items)}.tar"
        existed = os.path.isdir(path)
        if existed:
            with tarfile.open(os.path.join(self.dir, n), "w") as t: t.add(path, arcname=".")
        self.items.append({"kind": "tree", "uuid": part.get("uuid"), "partuuid": part.get("partuuid"), "rel": rel, "saved": n, "existed": existed})
        self._save()
    def note(self, **kw): self._open(); self.items.append(kw); self._save()

U = Undo()

def undo_part(it, devs):
    """The one partition an undo item belongs to. -> (partition or None, why not)"""
    hits = {d["name"]: d for d in devs if it.get("uuid") and d.get("uuid") == it["uuid"]}
    exact = {k: d for k, d in hits.items() if it.get("partuuid") and d.get("partuuid") == it["partuuid"]}
    hits = exact or hits or {d["name"]: d for d in devs if it.get("partuuid") and d.get("partuuid") == it["partuuid"]}
    if len(hits) > 1: return None, f"two disks look the same ({', '.join(sorted(hits))}: one is a copy); unplug the one that wasn't repaired and undo again"
    return next(iter(hits.values()), None), "couldn't find the partition"

def undo():
    sessions = sorted(d for d in os.listdir(UNDO_ROOT) if re.fullmatch(r"\d{8}-\d{6}", d)) if os.path.isdir(UNDO_ROOT) else []
    if not sessions: say("Nothing to undo: the boot doctor hasn't changed anything."); return 0
    last = os.path.join(UNDO_ROOT, sessions[-1])
    try: items = json.load(open(os.path.join(last, "manifest.json")))
    except Exception: say("The undo record of the last change couldn't be read; nothing was changed."); return 1
    devs = lsblk(); prot = protected(devs); bad = 0
    if any(it["kind"] in ("tree", "efientry", "bootorder", "winrecover") or it["kind"] == "file" and it["rel"] not in ("etc/fstab", "@/etc/fstab") for it in items) and not boot_gate(own_disks(devs)):
        say("Nothing was put back."); return 1
    say(f"Putting back what the boot doctor changed at {sessions[-1][9:11]}:{sessions[-1][11:13]} on {sessions[-1][:4]}-{sessions[-1][4:6]}-{sessions[-1][6:8]}.")
    for it in reversed(items):
        try:
            if it["kind"] in ("file", "tree"):
                part, why = undo_part(it, devs)
                if not part: say(f"  {it['rel']} was not put back: {why}"); bad += 1; continue
                if disk_of(part["name"], devs) in prot: say(f"  {it['rel']} is on a protected disk; skipped"); bad += 1; continue
                mp = M.rw(part["name"])
                if not mp: say(f"  couldn't open {part['name']} to put {it['rel']} back"); bad += 1; continue
                dst = os.path.join(mp, it["rel"])
                if it["kind"] == "file":
                    if it["existed"]: os.makedirs(os.path.dirname(dst), exist_ok=True); shutil.copy2(os.path.join(last, it["saved"]), dst)
                    elif os.path.exists(dst): os.remove(dst)
                else:
                    if it["existed"]:
                        with tarfile.open(os.path.join(last, it["saved"])) as t: t.getmembers()   # the saved copy must open before anything is removed
                    if os.path.isdir(dst): shutil.rmtree(dst)
                    if it["existed"]:
                        os.makedirs(dst, exist_ok=True)
                        with tarfile.open(os.path.join(last, it["saved"])) as t: t.extractall(dst)
                say(f"  put back: {it['rel']}" if it["existed"] else f"  removed (the doctor had added it): {it['rel']}")
            elif it["kind"] == "mkdir":
                part, _ = undo_part(it, devs)
                mp = M.rw(part["name"]) if part and disk_of(part["name"], devs) not in prot else None
                if mp and os.path.isdir(os.path.join(mp, it["rel"])):
                    try: os.rmdir(os.path.join(mp, it["rel"])); say(f"  removed the folder made: {it['rel']}")
                    except OSError: say(f"  left {it['rel']} in place (something was saved in it since)")
            elif it["kind"] == "efientry":
                rc, _ = run(["efibootmgr", "-b", it["num"], "-B"])
                say(f"  removed the start-up entry Boot{it['num']}" if rc == 0 else f"  couldn't remove start-up entry Boot{it['num']}")
            elif it["kind"] == "bootorder":
                if it.get("old"): run(["efibootmgr", "-o", it["old"]]); say("  put the start-up order back")
            elif it["kind"] == "winrecover":
                wu = os.path.join(STICK, "Undo", "windows-recover")
                newest = sorted(d for d in os.listdir(wu) if not d.startswith("undone-"))[-1:] if os.path.isdir(wu) else []
                if newest != [it.get("stamp")]: say("  Windows' start-up files were changed again since; use Windows Recover's own undo for those."); continue
                say("  Windows' start-up files were changed by Windows Recover; undoing that:")
                subprocess.run(["bash", os.path.join(HERE, "winrecover.sh"), "undo"], env={**os.environ, "STICK": STICK, "WINRECOVER_DISK": it.get("disk") or ""})
        except Exception:
            log(traceback.format_exc()); bad += 1; say(f"  couldn't put one change back ({it.get('rel') or it['kind']}); details in the log")
    if not bad: os.rename(last, os.path.join(UNDO_ROOT, "undone-" + sessions[-1]))   # otherwise keep it, so undo can be run again
    M.done()
    say(""); say(f"{time.strftime('%H:%M:%S')} FIXED the last boot doctor change was undone." if not bad else "Undone, except the items noted above. The saved copies are kept, so undo can be run again.")
    return 0 if not bad else 1

# ---------------------------------------------------------------- typed confirmation
def confirmed(disk, what):
    name = os.path.basename(disk)
    if (os.environ.get("BOOTDOCTOR_CONFIRM") or "").strip() == name: return True
    if sys.stdin and sys.stdin.isatty():
        say(f"  {what} rewrites start-up files on disk {name}. The old ones are saved first and undo puts them back.")
        try: ans = input(f"  Type the disk's name ({name}) to go ahead, or press Enter to skip: ").strip()
        except EOFError: ans = ""
        if ans == name: return True
    say(f"  Skipped: {what} needs the disk's name typed first. In the rescue system's command line, run this and type {name} when asked:")
    say(f"    MODE=auto python3 \"{os.path.abspath(__file__)}\"")
    return False

GATES = {}   # disk -> may its start-up be changed? Asked once per run
def boot_gate(disks):
    """The stick's own encryption check (encryption.py) before start-up files or the firmware's list change: BitLocker, or a
    disk the security chip unlocks, may then ask for its recovery key. True only if every disk may be changed."""
    for d in sorted(disks):
        if d not in GATES:
            try:
                if HERE not in sys.path: sys.path.insert(0, HERE)
                import encryption; encryption.STICK = STICK
                g = encryption.encryption_gate(d, "boot", mode="ask" if sys.stdin and sys.stdin.isatty() else "auto")   # only a person can say "I have the key"
                for n in g.notes: say(f"  {n}")
                GATES[d] = g.verdict != encryption.SKIP; why = g.reason
            except Exception: log(traceback.format_exc()); GATES[d] = False; why = f"Unbrick couldn't check whether {d} is encrypted, so its start-up wasn't changed."
            if not GATES[d]:
                say(f"  WARNING: {why}")
                say(f"  Once you have the recovery key, run this in the rescue system's command line, where it can ask you: MODE=auto python3 \"{os.path.abspath(__file__)}\"")
        if not GATES[d]: return False
    return True

def own_disks(devs):
    """The computer's own disks: the firmware's start-up list concerns every system on them."""
    prot = protected(devs)
    return {d["name"] for d in devs if d.get("type") == "disk" and d["name"] not in prot and not removable(d["name"], devs)
            and (d.get("fstype") or any(x.get("pkname") == d["name"] for x in devs))}

# ---------------------------------------------------------------- inspecting files
def elf_arch(root):
    for p in ("usr/bin/sh", "bin/sh", "usr/bin/bash", "usr/lib/systemd/systemd", "sbin/init"):
        f = os.path.join(root, p)
        for _ in range(8):
            if not os.path.islink(f): break
            t = os.readlink(f); f = os.path.join(root, t.lstrip("/")) if t.startswith("/") else os.path.join(os.path.dirname(f), t)
        h = readf(f, 20)
        if h and h[:4] == b"\x7fELF": return ELF_MACHINE.get(int.from_bytes(h[18:20], "little" if h[5] == 1 else "big"))
    return None

def cpio_walk(data, off=0):
    """Walk 'newc' cpio entries from off. Returns (end offset, names, complete?)."""
    names = []
    while off + 110 <= len(data):
        if data[off:off + 6] not in (b"070701", b"070702"): return off, names, False
        try: fsize = int(data[off + 54:off + 62], 16); nsize = int(data[off + 94:off + 102], 16)
        except ValueError: return off, names, False
        name = data[off + 110:off + 110 + nsize - 1].decode("utf-8", "replace")
        off = (off + 110 + nsize + 3) & ~3
        if name == "TRAILER!!!": return off, names, True
        names.append(name); off = (off + fsize + 3) & ~3
        if off > len(data): return off, names, False
    return off, names, False

def initrd_check(path):
    """Is this initramfs complete? Returns (ok, plain reason). Follows prepended microcode archives, then
    unpacks the compressed main part all the way to its end marker: a cut-off file fails here."""
    data = readf(path)
    if data is None: return False, "it can't be read"
    if len(data) == 0: return False, "it is empty (0 bytes)"
    if len(data) < 64 * 1024: return False, f"it is far too small ({len(data)} bytes)"
    off, all_names = 0, []
    while off < len(data):
        while off < len(data) and data[off] == 0: off += 1
        if off >= len(data): break
        head = data[off:off + 6]
        if head in (b"070701", b"070702"):
            off, names, ok = cpio_walk(data, off); all_names += names
            if not ok: return False, "it is cut off part-way (an unfinished update or a full disk)"
            continue
        raw = None
        try:
            if head[:2] == b"\x1f\x8b":
                d = zlib.decompressobj(31); raw = d.decompress(data[off:])
                if not d.eof: return False, "its compressed part is cut off part-way"
            elif head[:6] == b"\xfd7zXZ\x00": raw = lzma.decompress(data[off:])
            elif head[:4] == b"\x28\xb5\x2f\xfd" or head[:4] == b"\x02\x21\x4c\x18":
                tool = "zstd" if head[0] == 0x28 else "lz4"
                if not have(tool): return True, f"looks fine (compressed with {tool}; full test skipped)"
                p = subprocess.run([tool, "-dc"], input=data[off:], capture_output=True, timeout=120)
                if p.returncode != 0: return False, "its compressed part is cut off or damaged"
                raw = p.stdout
            elif head[:3] == b"BZh": import bz2; raw = bz2.decompress(data[off:])
            else: return True, "looks fine (unknown packing; not unpacked)"
        except (lzma.LZMAError, zlib.error, OSError, EOFError, ValueError):
            return False, "its compressed part is cut off or damaged"
        _, names, ok = cpio_walk(raw)
        all_names += names
        if not ok: return False, "it unpacks, but its contents stop part-way"
        break
    if not any(n.lstrip("./") in ("init", "usr/lib/systemd/systemd") for n in all_names):
        return False, "it has no start-up program inside (no /init)"
    return True, f"complete ({len(data) // 1048576} MB)"

def kernel_ok(path):
    h = readf(path, 0x240)
    if not h: return False
    size = os.path.getsize(path)
    if size < 1024 * 1024: return False
    return h[:2] in (b"MZ", b"\x1f\x8b") or h[0x202:0x206] == b"HdrS" or h[0x38:0x3c] == b"ARM\x64" or h[:4] in (b"\x28\xb5\x2f\xfd", b"\xfd7zX")

def parse_fstab(root):
    out = []
    for i, line in enumerate((text(os.path.join(root, "etc/fstab")) or "").splitlines()):
        s = line.strip()
        if not s or s.startswith("#"): continue
        f = s.split()
        if len(f) >= 2: out.append({"line": i, "spec": f[0], "mp": f[1].replace("\\040", " "), "type": f[2] if len(f) > 2 else "", "opts": f[3] if len(f) > 3 else ""})
    return out

def spec_like(old, part):
    """A new device name for part, written the same way the old one was (UUID= stays UUID=, PARTUUID= stays PARTUUID=)."""
    o = old.upper()
    if (o.startswith("PARTUUID=") or "/BY-PARTUUID/" in o) and part.get("partuuid"): return "PARTUUID=" + part["partuuid"]
    if part.get("uuid"): return "UUID=" + (part.get("uuid_raw") or part["uuid"])
    return "PARTUUID=" + part["partuuid"]

def os_name(root):
    t = text(os.path.join(root, "etc/os-release")) or text(os.path.join(root, "usr/lib/os-release")) or ""
    n = re.search(r'^PRETTY_NAME="?([^"\n]+)', t, re.M); i = re.search(r'^ID="?([^"\n]+)', t, re.M)
    return (n.group(1) if n else "Linux"), (i.group(1).lower() if i else "linux")

# ---------------------------------------------------------------- finding the systems on this computer
def discover(only_disk=None):
    devs = lsblk(); prot = protected(devs)
    parts = [d for d in devs if d.get("type") in ("part", "disk", "loop", "lvm", "crypt", "md") and d.get("fstype")]
    systems, esps, piboots, skipped = [], [], [], set()
    for p in parts:
        disk = disk_of(p["name"], devs)
        if only_disk and disk != only_disk: continue
        off = next((d for d in sorted(disks_of(p["name"], devs)) if d in prot), None)
        if off: skipped.add(f"{off} ({prot[off]})"); continue
        fs = p.get("fstype")
        if fs == "vfat":
            mp = M.get(p["name"])
            if not mp: continue
            p["mp"] = mp; p["disk"] = disk; M.known.append(p)
            if os.path.isfile(os.path.join(mp, "config.txt")) and (glob.glob(os.path.join(mp, "kernel*.img")) or glob.glob(os.path.join(mp, "bcm27*.dtb")) or os.path.isfile(os.path.join(mp, "cmdline.txt"))):
                piboots.append(p)
            elif (p.get("parttype") or "") in ESP_TYPES or ifind(mp, "EFI"):
                esps.append(p)
        elif fs in LINUX_FS:
            mp = M.get(p["name"])
            if not mp: systems.append({"kind": "unreadable", "part": p, "disk": disk}); continue
            root = mp
            if fs == "btrfs" and os.path.isfile(os.path.join(mp, "@/etc/fstab")): root = os.path.join(mp, "@")
            if os.path.isfile(os.path.join(root, "etc/fstab")) and (os.path.isdir(os.path.join(root, "usr")) or os.path.isdir(os.path.join(root, "bin"))):
                p["mp"] = mp; M.known.append(p); name, oid = os_name(root)
                systems.append({"kind": "linux", "part": p, "disk": disk, "root": root, "name": name, "id": oid})
        elif fs == "ntfs":
            mp = M.get(p["name"], fstype="ntfs")
            if mp and ifind(mp, "Windows/System32/config"): systems.append({"kind": "windows", "part": p, "disk": disk, "name": "Windows"})
    for s in systems:
        if s["kind"] != "linux": continue
        fstab = parse_fstab(s["root"]); s["fstab"] = fstab
        # the start-up partition this system uses: what its fstab says, else one on the same disk, else any
        esp = None
        for e in fstab:
            if e["mp"] in ("/boot/efi", "/efi", "/boot/firmware", "/boot") and e["type"] in ("vfat", "auto", "msdos", ""):
                r = resolve(e["spec"], devs, s["disk"])
                if isinstance(r, dict): esp = next((x for x in esps + piboots if x["name"] == r["name"]), None)
                s["esp_mp_in_root"] = e["mp"]
        if not esp: esp = next((x for x in piboots if x["disk"] == s["disk"]), None)
        if not esp: esp = next((x for x in esps if x["disk"] == s["disk"]), None)
        if not esp:   # on another disk only if this system's own loader is on it: never guess a disk to write to
            own = [x for x in esps if s["id"] in [n.lower() for n in os.listdir(ifind(x["mp"], "EFI") or x["mp"])]]
            if len(own) == 1: esp = own[0]
        s["esp"] = esp; s["pi"] = esp in piboots
        if s["pi"]: s["esp_mp_in_root"] = s.get("esp_mp_in_root") or ("/boot/firmware" if os.path.isdir(os.path.join(s["root"], "boot/firmware")) else "/boot")
        # a separate /boot partition
        s["boot"] = None
        for e in fstab:
            if e["mp"] == "/boot" and not (s["pi"] and e["type"] == "vfat"):   # on Arch the kernels are often on the EFI partition itself
                r = resolve(e["spec"], devs, s["disk"])
                if isinstance(r, dict):
                    mp = M.get(r["name"])
                    if mp: s["boot"] = dict(r, mp=mp)
        s["arch"] = elf_arch(s["root"]) or platform.machine()
    for e in esps:
        if ifind(e["mp"], "EFI/Microsoft/Boot") and not removable(e["disk"], devs) and not any(x["kind"] == "windows" and x["disk"] == e["disk"] for x in systems):
            systems.append({"kind": "windows", "part": None, "disk": e["disk"], "name": "Windows (start-up files only)"})
    for s in systems:
        if s["kind"] == "windows": s["esp"] = next((x for x in esps if x["disk"] == s["disk"] and ifind(x["mp"], "EFI/Microsoft")), None) or next((x for x in esps if x["disk"] == s["disk"]), None)
    return devs, systems, esps, piboots, skipped

# ---------------------------------------------------------------- chroot (for GRUB and initramfs rebuilds)
class Chroot:
    def __init__(self, s): self.s = s; self.binds = []
    def __enter__(self):
        s = self.s; r = s["root"]
        if s["arch"] != platform.machine() and not (s["arch"] in ("i386", "i686") and platform.machine() == "x86_64"):
            raise ChrootNo(f"this system is built for {s['arch']} and the rescue system runs on {platform.machine()}")
        if not M.rw(s["part"]["name"]): raise ChrootNo("its main disk couldn't be opened for writing")
        if s.get("boot"):
            self._mount(s["boot"]["name"], os.path.join(r, "boot"))
        if s.get("esp"):
            self._mount(s["esp"]["name"], os.path.join(r, (s.get("esp_mp_in_root") or "/boot/efi").lstrip("/")))
        for d in ("dev", "dev/pts", "proc", "sys", "run"):
            t = os.path.join(r, d); os.makedirs(t, exist_ok=True)
            if run(["mount", "--bind", "/" + d, t])[0] == 0: self.binds.append(t)
        if os.path.isdir("/sys/firmware/efi/efivars"):
            t = os.path.join(r, "sys/firmware/efi/efivars")
            if os.path.isdir(t) and run(["mount", "--bind", "/sys/firmware/efi/efivars", t])[0] == 0: self.binds.append(t)
        return self
    def _mount(self, dev, target):
        os.makedirs(target, exist_ok=True)
        if os.path.ismount(target): return
        if run(["mount", dev, target])[0] == 0: self.binds.append(target)
        else:   # already mounted read-only elsewhere by us: bind that, read-write
            src = M.rw(dev)
            if src and run(["mount", "--bind", src, target])[0] == 0: self.binds.append(target)
    def run(self, *cmd, t=600): return run(["chroot", self.s["root"], *cmd], t, env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"})
    def __exit__(self, *a):
        for t in reversed(self.binds):
            if run(["umount", t])[0] != 0: run(["umount", "-l", t])
class ChrootNo(Exception): pass

# ---------------------------------------------------------------- problems
class P:
    def __init__(self, stage, msg, why, fix=None, fixmsg=None, critical=True, nxt=None):   # nxt: the best next step when there's no fix
        self.stage, self.msg, self.why, self.fix, self.fixmsg, self.critical, self.nxt = stage, msg, why, fix, fixmsg, critical, nxt

def efi_entries():
    if not os.path.isdir("/sys/firmware/efi") or not have("efibootmgr"): return None
    rc, o = run(["efibootmgr", "-v"])
    if rc != 0: return None
    order = (re.search(r"BootOrder: (\S+)", o) or [None, ""])[1].split(",")
    ents = []
    for m in re.finditer(r"^Boot([0-9A-F]{4})(\*?) (.+?)\t(.*)$", o, re.M | re.I):
        hd = re.search(r"HD\((\d+),GPT,([0-9a-f-]+)", m.group(4), re.I); mbr = re.search(r"HD\((\d+),MBR,0x([0-9a-f]+)", m.group(4), re.I); f = re.search(r"File\(([^)]+)\)", m.group(4)) or re.search(r"\)/(\\.*?\.efi)", m.group(4), re.I)   # efibootmgr 18 dropped the "File(...)"
        ents.append({"num": m.group(1).upper(), "active": m.group(2) == "*", "label": m.group(3).strip(),
                     "partuuid": hd.group(2).lower() if hd else f"{int(mbr.group(2), 16):08x}-{int(mbr.group(1)):02x}" if mbr else None, "file": f.group(1) if f else None})
    return {"order": [x.upper() for x in order if x], "entries": ents}

def loader_dir(esp_mp, prefer=None):
    efi = ifind(esp_mp, "EFI")
    if not efi: return None
    cands = []
    for d in sorted(os.listdir(efi)):
        full = os.path.join(efi, d)
        if not os.path.isdir(full) or d.lower() in ("boot", "microsoft"): continue
        files = [f.lower() for f in os.listdir(full)]
        if any(f.startswith(("shim", "grub")) and f.endswith(".efi") for f in files): cands.append(full)
    pick = next((c for c in cands if prefer and os.path.basename(c).lower() == prefer.lower()), None)
    return pick or (cands[0] if cands else None)

def loader_file(ldir, arch):
    sfx = ARCH_EFI.get(arch, "x64")
    for n in (f"shim{sfx}.efi", f"grub{sfx}.efi"):
        f = ifind(ldir, n)
        if f and os.path.getsize(f) > 0: return f
    return None

def efi_path(esp_mp, f): return "\\" + os.path.relpath(f, esp_mp).replace("/", "\\")

def part_number(dev):
    return (text(f"/sys/class/block/{os.path.basename(dev)}/partition") or "").strip()

# ---- stage 1: firmware list
def stage_firmware(s, devs):
    esp = s.get("esp"); out = []
    fw = efi_entries()
    if fw is None:
        if not os.path.isdir("/sys/firmware/efi"):
            say("  skipped: the rescue system started the older (BIOS) way, so the computer's UEFI list can't be read from here.")
        else: say("  skipped: the computer's start-up list couldn't be read (efibootmgr isn't available).")
        return out
    if not esp: return out   # stage 2 reports the missing partition
    mine = [e for e in fw["entries"] if e["partuuid"] and e["partuuid"] == esp.get("partuuid")]
    want = "Windows Boot Manager" if s["kind"] == "windows" else None
    good = [e for e in mine if e["file"] and ifind(esp["mp"], e["file"])]
    broken = [e for e in mine if e["file"] and e not in good]
    for e in broken:
        out.append(P(1, f"the start-up entry \"{e['label']}\" (Boot{e['num']}) points to {e['file']}, which isn't on the EFI partition.",
                     "the firmware tries each entry in its list; one pointing at a missing file is skipped or shows 'no bootable device'.", critical=not good))
    if s["kind"] == "windows":
        if not any(e["label"].lower().startswith("windows boot manager") for e in good):
            spare = ifind(esp["mp"], "EFI/BOOT/BOOTX64.EFI") or ifind(esp["mp"], "EFI/BOOT/BOOTAA64.EFI")
            out.append(P(1, "the computer's start-up list has no working Windows Boot Manager entry" + (" (it may still start from the fallback loader)." if spare else "."),
                         "the firmware only starts what its list names; Windows Recover adds the entry back.", fix=lambda: win_fix(s), fixmsg="ran Windows Recover's start-up fix", critical=not spare))
        else: say("  ok: the computer's start-up list has a working Windows Boot Manager entry")
        return out
    ldir = loader_dir(esp["mp"], s.get("id"))
    lf = loader_file(ldir, s["arch"]) if ldir else None
    if not good:
        fallback = ifind(esp["mp"], f"EFI/BOOT/BOOT{ARCH_EFI.get(s['arch'], 'x64').upper()}.EFI")
        msg = f"the computer's start-up list has no working entry for {s['name']}" + (" (it may still start from the fallback loader)." if fallback else ".")
        fix = (lambda: add_entry(s, lf)) if lf else None
        out.append(P(1, msg, "the firmware keeps its own list of what to start, stored in the computer, not on the disk; a reset or a new disk empties it.",
                     fix=fix, fixmsg=f"added {s['name']} to the computer's start-up list and put it first", critical=not fallback))
    elif fw["order"] and not any(e["num"] in fw["order"] for e in good):
        e = good[0]
        out.append(P(1, f"the entry for {s['name']} (Boot{e['num']}) exists but isn't in the start-up order, so it's never tried.",
                     "the firmware only tries the entries listed in its BootOrder, in that order.",
                     fix=lambda: set_order([e["num"]] + fw["order"], fw["order"]), fixmsg=f"put Boot{e['num']} first in the start-up order"))
    else:
        missing = [n for n in fw["order"] if n not in [x["num"] for x in fw["entries"]]]
        if missing: say(f"  note: the start-up order lists entries that no longer exist ({', '.join(missing)}); harmless, they're skipped.")
        say(f"  ok: the computer's start-up list has \"{good[0]['label']}\" (Boot{good[0]['num']}), and its file is there")
    return out

def add_entry(s, lf):
    esp = s["esp"]; disk = esp["disk"]; pn = part_number(esp["name"])
    if not pn: say("  couldn't work out the EFI partition's number"); return False
    before = efi_entries() or {"order": [], "entries": []}
    label = s["name"].split(" GNU/Linux")[0][:40] or "Linux"
    rc, o = run(["efibootmgr", "-c", "-d", disk, "-p", pn, "-L", label, "-l", efi_path(esp["mp"], lf)])
    after = efi_entries() or {"entries": []}
    new = [e["num"] for e in after["entries"] if e["num"] not in [x["num"] for x in before["entries"]]]
    if rc != 0 or not new: say("  the computer refused the new start-up entry (some firmware locks its list); the fallback loader is the way round it"); return False
    U.note(kind="bootorder", old=",".join(before["order"])); U.note(kind="efientry", num=new[0])
    return True

def set_order(new, old):
    U.note(kind="bootorder", old=",".join(old))
    return run(["efibootmgr", "-o", ",".join(dict.fromkeys(new))])[0] == 0

# ---- stage 2: EFI partition
def stage_esp(s, devs):
    esp = s.get("esp"); out = []
    if s["kind"] == "windows": return stage_windows_files(s)
    if not esp:
        # GRUB in the disk's first sector, or its own small partition: this system was installed the older way, whatever the stick started as
        if b"GRUB" in (readf(s["disk"] or "", 512) or b"") or any((d.get("parttype") or "") == "21686148-6449-6e6f-744e-656564454649" for d in devs if disk_of(d["name"], devs) == s["disk"]) or not os.path.isdir("/sys/firmware/efi"):
            say("  ok: this system starts the older (BIOS) way, so it needs no EFI partition.")
            return out
        out.append(P(2, "no EFI start-up partition was found for this system.",
                     "UEFI computers only start programs from a small FAT partition marked 'EFI System'; without it there's nothing to start.",
                     nxt="copy your files off first (Copy my files off), then reinstall the system"))
        return out
    if not os.listdir(esp["mp"]):
        out.append(P(2, f"the EFI partition ({esp['name']}) is empty.", "the boot loader lives on this partition; GRUB has to be put back on it.",
                     fix=lambda: grub_reinstall(s), fixmsg="reinstalled GRUB onto the EFI partition"))
        return out
    ldir = loader_dir(esp["mp"], s.get("id")); sfx = ARCH_EFI.get(s["arch"], "x64")
    lf = loader_file(ldir, s["arch"]) if ldir else None
    if not lf:
        out.append(P(2, f"the EFI partition ({esp['name']}) has no boot loader for {s['name']} (no shim{sfx}.efi or grub{sfx}.efi).",
                     "the firmware starts a small loader program from this partition, and that loader starts the system.",
                     fix=lambda: grub_reinstall(s), fixmsg="reinstalled GRUB onto the EFI partition"))
        return out
    say(f"  ok: EFI partition {esp['name']} is readable and has {os.path.relpath(lf, esp['mp'])}")
    fb = ifind(esp["mp"], f"EFI/BOOT/BOOT{sfx.upper()}.EFI")
    if not fb or os.path.getsize(fb) == 0:
        out.append(P(2, f"the fallback loader EFI/BOOT/BOOT{sfx.upper()}.EFI is missing.",
                     "when the computer's own list is empty or broken, firmware starts this fixed file name instead; it's the safety net.",
                     fix=lambda: restore_fallback(s, ldir), fixmsg=f"put {s['name']}'s loader at the fallback path EFI/BOOT/BOOT{sfx.upper()}.EFI", critical=False))
    return out

def restore_fallback(s, ldir):
    esp = s["esp"]; mp = M.rw(esp["name"])
    if not mp: return False
    sfx = ARCH_EFI.get(s["arch"], "x64"); ldir = os.path.join(mp, os.path.relpath(ldir, esp["mp"]))
    efi = ifind(mp, "EFI"); bootdir = ifind(mp, "EFI/BOOT") or os.path.join(efi, "BOOT")
    U.tree(esp, mp, bootdir); os.makedirs(bootdir, exist_ok=True)
    shim = ifind(ldir, f"shim{sfx}.efi")
    for f in os.listdir(ldir):
        src = os.path.join(ldir, f)
        if os.path.isfile(src) and (f.lower().endswith(".efi") or f.lower() in ("grub.cfg", "bootx64.csv", "bootaa64.csv")):
            shutil.copy2(src, os.path.join(bootdir, f))
    main = shim or ifind(ldir, f"grub{sfx}.efi")
    shutil.copy2(main, os.path.join(bootdir, f"BOOT{sfx.upper()}.EFI"))
    return True

# ---- stage 3: boot loader (GRUB, systemd-boot)
def grub_cfg_path(s):
    for base, rel in (((s["boot"] or {}).get("mp"), "grub/grub.cfg"), ((s["boot"] or {}).get("mp"), "grub2/grub.cfg"),
                      (s["root"], "boot/grub/grub.cfg"), (s["root"], "boot/grub2/grub.cfg")):
        if base and os.path.isfile(os.path.join(base, rel)): return os.path.join(base, rel)
    return None

def boot_fs(s): return s["boot"] or s["part"]

def first_entry(cfg):
    m = re.search(r"^\s*menuentry\b.*?\{(.*?)^\s*\}", cfg, re.M | re.S)
    if not m: return None
    body = m.group(1)
    lin = re.search(r"^\s*linux(?:efi|16)?\s+(\S+)\s*(.*)$", body, re.M)
    ini = re.search(r"^\s*initrd(?:efi|16)?\s+(.+)$", body, re.M)
    srch = re.findall(r"search\b[^\n]*?--fs-uuid[^\n]*?([0-9a-fA-F-]{8,})\s*$", body, re.M)
    return {"kernel": lin.group(1) if lin else None, "args": lin.group(2) if lin else "",
            "initrd": ini.group(1).split() if ini else [], "search": srch}

def bls_entry(s):
    """Fedora and Red Hat keep each start-up entry in its own small file (loader/entries), not in grub.cfg. The newest one, or None."""
    d = os.path.join(boot_fs(s)["mp"] if s["boot"] else os.path.join(s["root"], "boot"), "loader/entries")
    for f in sorted(glob.glob(os.path.join(d, "*.conf")), key=os.path.getmtime, reverse=True):
        t = text(f) or ""; get = lambda k: (re.search(rf"^{k}\s+(.+)$", t, re.M) or [None, ""])[1].strip()
        if "0-rescue" in f or not get("linux"): continue
        return {"kernel": get("linux"), "args": get("options"), "initrd": [x for x in get("initrd").split() if not x.startswith("$")], "search": [], "file": f}
    return None

def boot_file(s, p):
    """A path as GRUB sees it (relative to the partition holding /boot) -> a real path here."""
    p = re.sub(r"^\([^)]*\)", "", p)
    return os.path.join(boot_fs(s)["mp"], p.lstrip("/"))

def root_arg_ok(arg, s, devs):
    if arg.startswith("/dev/") and not arg.startswith("/dev/disk/"): return None
    r = resolve(arg, devs, s["disk"])
    if r == "unknown": return None
    return isinstance(r, dict) and r["name"] == s["part"]["name"]

def stage_loader(s, devs):
    out = []
    if s["kind"] == "windows": return out
    esp = s.get("esp")
    sdboot = esp and ifind(esp["mp"], "loader/entries")
    cfgp = grub_cfg_path(s)
    if sdboot and not cfgp:
        for f in sorted(glob.glob(os.path.join(sdboot, "*.conf"))):
            t = text(f) or ""; opt = re.search(r"^options\s+(.*)$", t, re.M)
            ra = re.search(r"\broot=(\S+)", opt.group(1)) if opt else None
            if ra and root_arg_ok(ra.group(1), s, devs) is False:
                out.append(P(3, f"systemd-boot entry {os.path.basename(f)} starts from root={ra.group(1)}, which isn't this system's disk.",
                             "the boot loader tells the kernel which disk holds the system; a stale name means 'can't find root'.",
                             fix=lambda f=f, old=ra.group(1): replace_in(esp, f, "root=" + old, "root=" + spec_like(old, s["part"])), fixmsg="pointed the entry at the right disk"))
        if not out: say("  ok: systemd-boot entries found")
        return out
    # ESP stub (Debian/Ubuntu signed GRUB reads EFI/<id>/grub.cfg first, which finds /boot by its UUID)
    ldir = loader_dir(esp["mp"], s.get("id")) if esp and not s.get("pi") else None
    stub = ifind(ldir, "grub.cfg") if ldir else None
    if stub:
        t = text(stub) or ""; m = re.search(r"search\.fs_uuid\s+(\S+)|search\b[^\n]*--fs-uuid[^\n]*?\s([0-9a-fA-F-]{8,})\s", t)
        u = (m.group(1) or m.group(2)).lower() if m else None
        if u and u != (boot_fs(s).get("uuid") or ""):
            good = boot_fs(s)["uuid"]
            out.append(P(3, f"GRUB's small settings file on the EFI partition looks for a disk {u} that isn't this system's ({good}).",
                         "the loader on the EFI partition first has to find the partition with /boot; it searches for it by its ID (UUID).",
                         fix=lambda stub=stub, u=u, good=good: replace_in(esp, stub, u, good), fixmsg="pointed GRUB's EFI settings at the right partition"))
    if not cfgp:
        out.append(P(3, "GRUB's settings file (grub.cfg) is missing, so GRUB stops at a 'grub>' prompt.",
                     "GRUB reads grub.cfg to know which kernel to start and with which disk; it's generated from the installed kernels.",
                     fix=lambda: regen_grub(s), fixmsg="rebuilt GRUB's settings from the installed kernels"))
        return out
    cfg = text(cfgp) or ""
    bls = "blscfg" in cfg; e = bls_entry(s) if bls else first_entry(cfg)
    if bls and not e:
        out.append(P(3, "GRUB has no start-up entries (the loader/entries folder in /boot is empty or missing).",
                     "Fedora and Red Hat keep one small file per kernel there; with none, GRUB has nothing to start.",
                     nxt="the kernel package has to be put back: ask someone who knows Linux, or reinstall the system over itself keeping /home"))
        return out
    if not e or not e["kernel"]:
        out.append(P(3, "GRUB's settings file has no start-up entry in it (empty or cut off).",
                     "each 'menuentry' in grub.cfg is one way to start; with none, GRUB has nothing to start.",
                     fix=lambda: regen_grub(s), fixmsg="rebuilt GRUB's settings from the installed kernels"))
        return out
    problems = []
    for su in e["search"]:
        if not any((d.get("uuid") or "") == su.lower() for d in devs): problems.append(f"it looks for a disk {su} that doesn't exist")
    ra = re.search(r"\broot=(\S+)", e["args"])
    if ra and root_arg_ok(ra.group(1), s, devs) is False: problems.append(f"it tells the kernel the system is on root={ra.group(1)}, which isn't this disk")
    if not os.path.isfile(boot_file(s, e["kernel"])): problems.append(f"the kernel it starts ({e['kernel']}) isn't there")
    for i in e["initrd"]:
        if not os.path.isfile(boot_file(s, i)): problems.append(f"the start-up bundle it loads ({i}) isn't there")
    if not e["initrd"]:
        kv = re.sub(r"^.*?vmlinu[xz]-", "", e["kernel"])
        if any(k["ver"] == kv and k["initrd"] for k in kernels(s)): problems.append("it starts the kernel without its start-up bundle (initramfs), so the main disk can't be opened")
    if problems:
        dg = text(os.path.join(s["root"], "etc/default/grub")) or ""
        m = re.search(r"^\s*GRUB_CMDLINE_LINUX\w*=.*?\broot=([^\s\"']+)", dg, re.M)
        if m and root_arg_ok(m.group(1), s, devs) is False:
            old = m.group(1); f = os.path.join(s["root"], "etc/default/grub")
            out.append(P(3, f"/etc/default/grub forces root={old}, which isn't this disk; rebuilding GRUB's settings would copy the mistake.",
                         "GRUB's settings are generated from /etc/default/grub, so a hard-coded disk name there comes back every time.",
                         fix=lambda: replace_in(s["part"], f, "root=" + old, "root=" + spec_like(old, s["part"])), fixmsg="fixed the disk name in /etc/default/grub"))
        out.append(P(3, "GRUB's first start-up entry is wrong: " + "; ".join(problems) + ".",
                     "grub.cfg names the kernel file and the disk with the system; after a disk swap, clone or kernel update it can go stale.",
                     fix=(lambda: replace_in(boot_fs(s), e["file"], "root=" + ra.group(1), "root=" + spec_like(ra.group(1), s["part"]))) if bls and ra and root_arg_ok(ra.group(1), s, devs) is False
                     else None if bls else lambda: regen_grub(s, ra.group(1) if ra else None),
                     fixmsg="pointed the start-up entry at the right disk" if bls else "rebuilt GRUB's settings from the installed kernels"))
    else: say(f"  ok: GRUB's settings start {e['kernel']} from the right disk")
    return out

def replace_in(part, path, old, new):
    mp = M.rw(part["name"])
    if not mp: return False
    real = os.path.join(mp, os.path.relpath(path, part["mp"]))
    t = edit_text(real)
    if t is None or old not in t: return False
    U.file(part, mp, real)
    put_text(real, t.replace(old, new))
    return True

def regen_grub(s, bad_root=None):
    cfgp = grub_cfg_path(s) or os.path.join(s["root"], "boot/grub/grub.cfg")
    bp = boot_fs(s)
    if os.path.exists(cfgp): U.file(bp, bp["mp"], cfgp)
    else: U.note(kind="file", uuid=bp.get("uuid"), partuuid=bp.get("partuuid"), rel=os.path.relpath(cfgp, bp["mp"]), saved="", existed=False)
    r = s["root"]
    if os.path.exists(os.path.join(r, "usr/sbin/update-grub")): cmd = ["update-grub"]
    elif os.path.exists(os.path.join(r, "usr/sbin/grub2-mkconfig")): cmd = ["grub2-mkconfig", "-o", "/boot/grub2/grub.cfg"]
    else: cmd = ["grub-mkconfig", "-o", "/boot/grub/grub.cfg"]
    try:
        with Chroot(s) as c: rc, _ = c.run(*cmd)
    except ChrootNo as e: say(f"  can't rebuild GRUB's settings here: {e}"); rc = 1
    if rc == 0: return True
    if bad_root and os.path.exists(cfgp):   # last resort: just correct the disk name in place
        return replace_in(bp, cfgp, "root=" + bad_root, "root=" + spec_like(bad_root, s["part"]))
    return False

def grub_reinstall(s):
    esp = s.get("esp")
    if not esp: return False
    target = GRUB_TARGET.get(s["arch"])
    if not target or not os.path.isdir(os.path.join(s["root"], "usr/lib/grub", target)):
        say(f"  GRUB's {target or s['arch']} files aren't installed in this system, so it can't be reinstalled from here."); return False
    if not confirmed(esp["disk"], "Reinstalling GRUB"): return None
    mp = M.rw(esp["name"])
    if not mp: return False
    efi = ifind(mp, "EFI") or os.path.join(mp, "EFI")
    U.tree(esp, mp, efi)
    bid = s.get("id") or "linux"
    em = s.get("esp_mp_in_root") or "/boot/efi"
    try:
        with Chroot(s) as c:
            rc, _ = c.run("grub-install", f"--target={target}", f"--efi-directory={em}", f"--bootloader-id={bid}", "--no-nvram")
            if rc == 0 and not grub_cfg_path(s): regen_grub(s)
    except ChrootNo as e: say(f"  can't reinstall GRUB here: {e}"); return False
    return rc == 0

# ---- stage 4: kernel + initramfs
def kernels(s):
    b = boot_fs(s)["mp"] if s["boot"] else os.path.join(s["root"], "boot")
    out = []
    for k in sorted(glob.glob(os.path.join(b, "vmlinu[xz]-*")) + glob.glob(os.path.join(b, "Image-*"))):
        ver = re.sub(r"^(vmlinu[xz]|Image)-", "", os.path.basename(k))
        if ver.endswith((".old", ".bak")) or ver.startswith("0-rescue"): continue   # Fedora's spare kernel never has a drivers folder
        ini = next((p for p in (f"initrd.img-{ver}", f"initramfs-{ver}.img", f"initrd-{ver}", f"initramfs-{ver}") if os.path.exists(os.path.join(b, p))), None)
        out.append({"ver": ver, "kernel": k, "initrd": os.path.join(b, ini) if ini else None, "bootdir": b,
                    "initrd_name": ini or (f"initramfs-{ver}.img" if os.path.exists(os.path.join(s["root"], "usr/bin/dracut")) else f"initrd.img-{ver}")})
    return out

def moddir(s, ver):
    for d in ("lib/modules", "usr/lib/modules"):
        base = os.path.join(s["root"], d)
        if os.path.isdir(os.path.join(base, ver)): return os.path.join(base, ver)
        short = re.fullmatch(r"(\d+\.\d+)-x86_64", ver)   # Arch, Alpine and Manjaro name the file after the package (vmlinuz-linux, -lts, -6.6-x86_64)
        for m in sorted(os.listdir(base)) if os.path.isdir(base) and (short or not ver[:1].isdigit()) else []:
            if (text(os.path.join(base, m, "pkgbase")) or "").strip() == ver or m.endswith("-" + ver) or short and m.startswith(short.group(1) + "."): return os.path.join(base, m)
    return None

def stage_kernel(s, devs):
    out = []
    if s["kind"] == "windows": return out
    ks = kernels(s)
    if s.get("pi") and not ks:
        mods = [d for d in ("lib/modules", "usr/lib/modules") if os.path.isdir(os.path.join(s["root"], d)) and os.listdir(os.path.join(s["root"], d))]
        if not mods: out.append(P(4, "the system has no kernel drivers folder (/lib/modules is empty).", "the kernel loads its drivers from /lib/modules; without them the SD card and USB don't work."))
        else: say("  ok: the Pi's kernel drivers are there (the kernel itself is on the boot partition)")
        return out
    if not ks:
        out.append(P(4, "no Linux kernel was found in /boot.", "GRUB starts a kernel file (vmlinuz-...) from /boot; an interrupted update can leave none.",
                     nxt="the kernel package has to be put back: run Repair this computer, which reinstalls damaged packages, or ask someone who knows Linux"))
        return out
    usable = 0
    for k in ks:
        bad = []
        if not kernel_ok(k["kernel"]): bad.append(("kernel", f"the kernel file vmlinuz-{k['ver']} is empty or damaged"))
        if not moddir(s, k["ver"]): bad.append(("mods", f"it has no matching drivers folder (/lib/modules/{k['ver']})"))
        if not k["initrd"]: bad.append(("initrd", "its start-up bundle (initramfs) is missing"))
        else:
            ok, why = initrd_check(k["initrd"])
            if not ok: bad.append(("initrd", f"its start-up bundle (initramfs) is broken: {why}"))
        if not bad: usable += 1; say(f"  ok: kernel {k['ver']} with its drivers and a complete start-up bundle"); continue
        only_initrd = all(b[0] == "initrd" for b in bad)
        out.append(P(4, f"kernel {k['ver']}: " + "; ".join(b[1] for b in bad) + ".",
                     "the initramfs is a small bundle the kernel unpacks first to find and open the main disk; it's rebuilt from the installed drivers." if only_initrd
                     else "the kernel and its /lib/modules drivers come as one package; a half-finished update leaves them mismatched. Reinstall that kernel package.",
                     nxt="that kernel package has to be put back: run Repair this computer, which reinstalls damaged packages, or ask someone who knows Linux",
                     fix=(lambda k=k: rebuild_initrd(s, k)) if only_initrd and moddir(s, k["ver"]) else None,
                     fixmsg=f"rebuilt the start-up bundle for kernel {k['ver']}", critical=True))
    if usable and out:
        for p in out: p.critical = False   # GRUB's menu can still start a working kernel
        say(f"  {usable} kernel(s) are fine; the older one can be picked from GRUB's menu ('Advanced options') meanwhile.")
    return out

def rebuild_initrd(s, k):
    bp = boot_fs(s); path = k["initrd"] or os.path.join(k["bootdir"], k["initrd_name"])
    if os.path.exists(path): U.file(bp, bp["mp"], path)
    else: U.note(kind="file", uuid=bp.get("uuid"), partuuid=bp.get("partuuid"), rel=os.path.relpath(path, bp["mp"]), saved="", existed=False)
    r = s["root"]
    if os.path.exists(os.path.join(r, "usr/sbin/update-initramfs")): cmd = ["update-initramfs", "-c" if not k["initrd"] else "-u", "-k", k["ver"]]
    elif os.path.exists(os.path.join(r, "usr/bin/dracut")): cmd = ["dracut", "-f", "/boot/" + k["initrd_name"], k["ver"]]
    elif os.path.exists(os.path.join(r, "usr/bin/mkinitcpio")): cmd = ["mkinitcpio", "-P"]
    else: say("  no initramfs builder (update-initramfs, dracut, mkinitcpio) is installed in this system."); return False
    if k["initrd"] and os.path.exists(path) and cmd[0] == "update-initramfs":
        try: os.remove(os.path.join(M.rw(bp["name"]) or bp["mp"], os.path.relpath(path, bp["mp"])))   # a broken file makes -u refuse
        except OSError: pass
        cmd[1] = "-c"
    try:
        with Chroot(s) as c: rc, _ = c.run(*cmd, t=900)
    except ChrootNo as e: say(f"  can't rebuild it here: {e}"); return False
    if rc != 0: say("  the rebuild didn't finish; details are in the log"); return False
    if grub_cfg_path(s): regen_grub(s)   # so GRUB's menu loads the new bundle too
    return True

# ---- stage 5: root file system + fstab
def stage_root(s, devs):
    out = []
    if s["kind"] == "windows": return out
    st = ""
    if s["part"].get("fstype") in ("ext4", "ext3", "ext2") and have("dumpe2fs"):
        rc, o = run(["dumpe2fs", "-h", s["part"]["name"]], 30)
        st = (re.search(r"Filesystem state:\s*(.+)", o) or [None, ""])[1].strip()
    if "error" in st:
        out.append(P(5, f"the main file system ({s['part']['name']}) is marked as having errors.",
                     "Linux checks the file system at start-up and stops if it can't repair it; Disk surgeon repairs it from here.", critical=False))
    try:
        sv = os.statvfs(s["root"]); free = sv.f_bavail * sv.f_frsize
        if free < 50 * 1024 * 1024: out.append(P(5, f"the main disk is full ({free // 1048576} MB free).", "a full disk stops start-up services writing their files; delete or move something large.", critical=False))
    except OSError: pass
    fstab = parse_fstab(s["root"])
    if not fstab: out.append(P(5, "the list of disks to open at start-up (/etc/fstab) is empty or missing.", "it tells Linux which disk is the main one and where the others go.", critical=False))
    for e in fstab:
        if e["type"] in ("proc", "tmpfs", "sysfs", "devpts", "none", "nfs", "nfs4", "cifs", "fuse", "bind") or "bind" in e["opts"].split(","): continue
        r = resolve(e["spec"], devs, s["disk"])
        if r == "unknown" or isinstance(r, dict): continue
        if {"noauto", "x-systemd.automount"} & set(e["opts"].split(",")): continue   # not opened at start-up, so it can't stop it
        target = None
        if e["mp"] == "/": target = s["part"]
        elif s.get("esp") and e["mp"] == s.get("esp_mp_in_root") or e["mp"] in ("/boot/efi", "/efi") and s.get("esp"): target = s["esp"]
        elif e["mp"] == "/boot" and s.get("boot"): target = s["boot"]
        locked = [d for d in devs if (d.get("fstype") or "").lower() in ("crypto_luks", "lvm2_member", "linux_raid_member", "zfs_member") and not any(x.get("pkname") == d["name"] for x in devs)]
        if not target and locked:
            say(f"  note: {e['mp']} ({e['spec']}) wasn't found, but {locked[0]['name']} is locked or part of a disk group, so it's probably in there. Left alone."); continue
        nofail = "nofail" in e["opts"].split(",")
        if target:
            new = spec_like(e["spec"], target)
            out.append(P(5, f"/etc/fstab opens {e['mp']} from {e['spec']}, a disk that doesn't exist; it's really {new}.",
                         "fstab names each disk by its ID; after a clone, re-format or disk swap the IDs change and start-up waits, then gives up.",
                         fix=lambda e=e, new=new: fstab_edit(s, e, spec=new), fixmsg=f"pointed {e['mp']} at {new} in /etc/fstab", critical=e["mp"] in ("/", "/boot")))
        elif not nofail and e["type"] != "swap" or (e["type"] == "swap" and not nofail):
            out.append(P(5, f"/etc/fstab opens {e['mp']} from {e['spec']}, a disk that isn't connected; start-up waits 90 seconds, then stops in emergency mode.",
                         "every disk in fstab must be there at start-up unless it's marked 'nofail' (optional).",
                         fix=lambda e=e: fstab_edit(s, e, nofail=True), fixmsg=f"marked {e['mp']} as optional (nofail) so start-up carries on without it", critical=e["type"] != "swap"))
    if not out: say(f"  ok: the main file system opens{' (' + st + ')' if st else ''} and every disk in /etc/fstab exists")
    return out

def fstab_edit(s, e, spec=None, nofail=False):
    mp = M.rw(s["part"]["name"])
    if not mp: return False
    path = os.path.join(s["root"].replace(s["part"]["mp"], mp, 1), "etc/fstab")
    lines = (edit_text(path) or "").split("\n")
    i = e["line"]; f = lines[i].split()
    if not f or f[0] != e["spec"]: return False
    U.file(s["part"], mp, path)
    if spec: f[0] = spec
    if nofail:
        while len(f) < 4: f.append("defaults")
        f[3] += ",nofail,x-systemd.device-timeout=10s"
    while len(f) < 6: f.append("defaults" if len(f) == 3 else "0")   # with fewer, the note below would be read as part of the line
    lines[i] = "\t".join(f) + f"\t# boot doctor {time.strftime('%F')}: was {e['spec'] if spec else 'not optional'}"
    put_text(path, "\n".join(lines))
    return True

# ---- stage 6: start-up services (journal of the last start)
FAIL_PATTERNS = [
    (r"Timed out waiting for device (\S+)", "start-up waited for the disk {0}, which never appeared"),
    (r"Failed to mount (.+?)\.?$", "it couldn't open {0}"),
    (r"Dependency failed for (.+?)\.?$", "{0} couldn't start because something it needs failed"),
    (r"Failed to start (.+?)\.?$", "{0} failed to start"),
    (r"(\S+\.service): Failed with result '([^']+)'", "{0} failed ({1})"),
    (r"Kernel panic - not syncing: (.+)", "the kernel stopped: {0}"),
    (r"(Unable to mount root fs.*)", "the kernel couldn't open the main disk: {0}"),
    (r"Failed to switch root", "the start-up bundle couldn't hand over to the main system"),
]
def stage_services(s, devs):
    out = []
    if s["kind"] == "windows": return out
    jd = os.path.join(s["root"], "var/log/journal")
    if os.path.isdir(jd) and not os.listdir(jd):
        say("  skipped: start-up logs are switched on, but no start has been recorded yet."); return out
    if not os.path.isdir(jd):
        say("  skipped: this system doesn't keep its start-up log between starts (/var/log/journal), so the last start can't be read.")
        if os.path.isdir(os.path.join(s["root"], "etc/systemd")):
            out.append(P(6, "start-up logs aren't kept, so next time the reason a start failed is lost.",
                         "systemd keeps its log on disk only if /var/log/journal exists.",
                         fix=lambda: keep_journal(s), fixmsg="switched on keeping start-up logs (made /var/log/journal)", critical=False))
        return out
    if not have("journalctl"): say("  skipped: journalctl isn't available in the rescue system"); return out
    rc, o = run(["journalctl", "-D", jd, "--list-boots", "--no-pager"], 60)
    ids = re.findall(r"\b([0-9a-f]{32})\b", o)
    if not ids: say("  skipped: the start-up log has no starts recorded"); return out
    rc, o = run(["journalctl", "-D", jd, "-b", ids[-1], "--no-pager", "-o", "cat"], 120)
    lines = o.splitlines(); first = None
    for ln in lines:
        for pat, fmt in FAIL_PATTERNS:
            m = re.search(pat, ln)
            if m: first = (ln.strip(), fmt.format(*[x.replace("\\x2d", "-") for x in m.groups()])); break
        if first: break
    emergency = any(re.search(r"emergency mode|Started (Emergency Shell|emergency\.service)|Reached target .*Emergency", l, re.I) for l in lines)
    reached = [l for l in lines if re.search(r"Reached target .*(Multi-User|Graphical)", l)]
    if first:
        hint = ""
        if re.search(r"waiting for device|Failed to mount|root fs", first[0], re.I): hint = " Stage 5 (the disks in /etc/fstab) is where that gets fixed."
        out.append(P(6, f"in the last start{' (it dropped into emergency mode)' if emergency else ''}, the first failure was: {first[1]}.{hint}",
                     "the log of the last start shows the order things started in; the first failure is usually the cause, the rest follow from it.",
                     critical=emergency or not reached))
        say(f"  log line: {first[0][:160]}")
    elif emergency:
        out.append(P(6, "the last start stopped in emergency mode, with no clear failure logged before it.", "emergency mode means a disk in fstab or a core service failed; stage 5 checks the disks."))
    else:
        say(f"  ok: the last recorded start {'reached the desktop/login' if reached else 'shows no failures'}")
    return out

def keep_journal(s):
    mp = M.rw(s["part"]["name"])
    if not mp: return False
    rel = os.path.relpath(os.path.join(s["root"], "var/log/journal"), s["part"]["mp"])
    os.makedirs(os.path.join(mp, rel), exist_ok=True)
    U.note(kind="mkdir", uuid=s["part"].get("uuid"), rel=rel); return True

# ---- Raspberry Pi stages (boot FAT partition instead of EFI + GRUB)
PI_KEYS = re.compile(r"^\s*(#.*|\[.*\]|[A-Za-z0-9_]+(\[[0-9]+\])?\s*=.*|dtoverlay\s*=.*|dtparam\s*=.*|include\s+\S+|initramfs\s+\S+.*)?\s*$")
def stage_pi_boot(s, devs):
    out = []; b = s["esp"]; mp = b["mp"]
    cfg = text(os.path.join(mp, "config.txt")) or ""
    kernel = re.search(r"^\s*kernel\s*=\s*(\S+)", cfg, re.M)
    imgs = [os.path.basename(x) for x in glob.glob(os.path.join(mp, "kernel*.img")) if os.path.getsize(x) > 1024 * 1024]
    if kernel and not os.path.isfile(os.path.join(mp, kernel.group(1))):
        out.append(P(2, f"config.txt says kernel={kernel.group(1)}, but there's no such file on the boot partition.",
                     "the Pi's firmware loads exactly the kernel named in config.txt.",
                     fix=(lambda: comment_line(b, "config.txt", r"^\s*kernel\s*=")) if imgs else None, fixmsg="removed the kernel= line so the Pi picks its own kernel*.img"))
    elif not imgs:
        out.append(P(2, "the boot partition has no kernel*.img (or they're empty).", "the Pi's firmware starts kernel8.img / kernel7l.img / kernel_2712.img from this partition; reinstall the raspberrypi-kernel package or copy them from a fresh Raspberry Pi OS image."))
    else: say(f"  ok: boot partition {b['name']} has {', '.join(sorted(imgs))}")
    ini = re.search(r"^\s*initramfs\s+(\S+)", cfg, re.M)
    if ini and not os.path.isfile(os.path.join(mp, ini.group(1))):
        out.append(P(2, f"config.txt loads the start-up bundle {ini.group(1)}, which isn't on the boot partition.", "a missing initramfs stops the Pi straight after the rainbow screen.",
                     fix=lambda: comment_line(b, "config.txt", r"^\s*initramfs\s"), fixmsg="switched off the missing initramfs line in config.txt"))
    junk = [l for l in cfg.splitlines() if not PI_KEYS.match(l)]
    if junk: out.append(P(2, f"config.txt has {len(junk)} line(s) the Pi won't understand, e.g. \"{junk[0][:60]}\".", "the firmware ignores lines it can't read, so a setting you added may not apply.", critical=False))
    if "\r\n" in cfg: say("  note: config.txt was saved with Windows line endings; the Pi copes, but some tools don't.")
    if not glob.glob(os.path.join(mp, "*.dtb")) and not os.path.isdir(os.path.join(mp, "overlays")):
        out.append(P(2, "the boot partition has no device-tree files (*.dtb, overlays/).", "the Pi's firmware gives the kernel a description of the board from these; without them it stops at a blank screen."))
    return out

def comment_line(part, name, pat):
    mp = M.rw(part["name"]); path = os.path.join(mp, name); t = edit_text(path)
    if t is None: return False
    U.file(part, mp, path)
    t2 = "\n".join(("#" + l + "  # boot doctor") if re.match(pat, l) else l for l in t.split("\n"))
    put_text(path, t2)
    return True

def stage_pi_cmdline(s, devs):
    out = []; b = s["esp"]; path = os.path.join(b["mp"], "cmdline.txt"); t = text(path)
    if t is None:
        out.append(P(3, "cmdline.txt is missing from the boot partition.", "it tells the Pi's kernel which partition holds the system.",
                     fix=lambda: write_cmdline(s, None), fixmsg="wrote a standard cmdline.txt pointing at the system partition"))
        return out
    lines = [l for l in t.splitlines() if l.strip()]
    if len(lines) > 1:
        out.append(P(3, "cmdline.txt has more than one line; the Pi only reads the first, so the rest is ignored.", "cmdline.txt must be one single line.",
                     fix=lambda: write_cmdline(s, " ".join(" ".join(l.split()) for l in lines)), fixmsg="joined cmdline.txt into one line", critical=False))
    one = " ".join(lines)
    m = re.search(r"\broot=(\S+)", one)
    if not m:
        out.append(P(3, "cmdline.txt has no root= setting, so the kernel doesn't know where the system is.", "root=PARTUUID=... names the system partition.",
                     fix=lambda: write_cmdline(s, one + f" root=PARTUUID={s['part']['partuuid']}"), fixmsg="added root= to cmdline.txt"))
    elif root_arg_ok(m.group(1), s, devs) is False:
        new = spec_like(m.group(1), s["part"]) if m.group(1).upper().startswith(("PARTUUID", "UUID")) else "PARTUUID=" + s["part"]["partuuid"]
        out.append(P(3, f"cmdline.txt starts the system from root={m.group(1)}, but the system partition is {new}.",
                     "every SD card gets its own ID (PARTUUID) when it's written; copying files to a new card or re-imaging changes it, and the kernel waits forever.",
                     fix=lambda: write_cmdline(s, one.replace("root=" + m.group(1), "root=" + new)), fixmsg=f"pointed cmdline.txt at root={new}"))
    else: say(f"  ok: cmdline.txt starts the system from {m.group(1)}, which is this partition")
    return out

def write_cmdline(s, line):
    b = s["esp"]; mp = M.rw(b["name"])
    if not mp: return False
    path = os.path.join(mp, "cmdline.txt"); U.file(b, mp, path)
    if line is None: line = f"console=serial0,115200 console=tty1 root=PARTUUID={s['part']['partuuid']} rootfstype={s['part'].get('fstype') or 'ext4'} fsck.repair=yes rootwait"
    with open(path, "w") as f: f.write(line.strip() + "\n")
    return True

# ---- Windows (checked here, repaired by winrecover.sh)
WIN_REPAIR = "only Windows' own tools can rebuild these: start from a Windows installation stick, then Repair your computer > Troubleshoot > Startup Repair"
def windows_bios(s):
    """Windows set up the older (BIOS) way has bootmgr and Boot/BCD at the top of a partition on its disk, and no EFI partition."""
    devs = lsblk()
    for p in devs:
        if p.get("fstype") not in ("ntfs", "vfat") or s["disk"] not in disks_of(p["name"], devs): continue
        mp = M.get(p["name"], fstype=p["fstype"])
        if mp and ifind(mp, "bootmgr"): return p["name"], ifind(mp, "Boot/BCD")
    return None

def stage_windows_files(s):
    out = []; esp = s.get("esp")
    fix = lambda: win_fix(s)
    old = None if esp else windows_bios(s)
    if old:
        if old[1] and (readf(old[1], 4) or b"") == b"regf": say(f"  ok: Windows starts the older (BIOS) way; its Boot Manager and settings (BCD) are on {old[0]}")
        else: out.append(P(3, f"Windows starts the older (BIOS) way, and its start-up settings (Boot/BCD on {old[0]}) are {'damaged' if old[1] else 'missing'}.",
                           "BCD is a small registry file listing what Windows Boot Manager can start.",
                           nxt=WIN_REPAIR))
        return out
    if not esp:
        out.append(P(2, "Windows has no EFI start-up partition on its disk.", "UEFI PCs start Windows Boot Manager from that small partition.", fix=fix, fixmsg="ran Windows Recover's start-up fix", nxt=WIN_REPAIR)); return out
    bm = ifind(esp["mp"], "EFI/Microsoft/Boot/bootmgfw.efi"); bcd = ifind(esp["mp"], "EFI/Microsoft/Boot/BCD")
    if not bm or os.path.getsize(bm) == 0:
        out.append(P(2, "Windows Boot Manager (bootmgfw.efi) is missing from the EFI partition.", "the firmware starts bootmgfw.efi, which starts Windows.", fix=fix, fixmsg="Windows Recover refreshed Windows' start-up files"))
    if not bcd or (readf(bcd, 4) or b"") != b"regf":
        out.append(P(3, "Windows' start-up settings (BCD) are " + ("missing." if not bcd else "damaged (not a valid settings file)."),
                     "BCD is a small registry file listing what Windows Boot Manager can start; without it you see error 0xc000000f.", fix=fix, fixmsg="Windows Recover refreshed Windows' start-up files", nxt=WIN_REPAIR))
    if not out: say(f"  ok: Windows Boot Manager and its settings (BCD) are on {esp['name']}")
    return out

def win_fix(s):
    if getattr(win_fix, "done", False): say("  (Windows Recover's start-up fix already ran above.)"); return None
    win_fix.done = True
    w = os.path.join(HERE, "winrecover.sh")
    if not os.path.isfile(w): say("  Windows Recover isn't on this stick."); return False
    wu = os.path.join(STICK, "Undo", "windows-recover")
    before = set(os.listdir(wu)) if os.path.isdir(wu) else set()
    M.done()   # winrecover mounts Windows and the EFI partition itself
    p = subprocess.run(["bash", w, "startup"], env={**os.environ, "STICK": STICK, "WINRECOVER_DISK": s["disk"]})
    after = set(os.listdir(wu)) if os.path.isdir(wu) else set()
    if after - before: U.note(kind="winrecover", stamp=sorted(after - before)[-1], disk=s["disk"])   # only undo what this run changed
    M.again()
    return p.returncode == 0

# ---------------------------------------------------------------- the doctor
STAGES_LINUX = [("Firmware start-up list (UEFI boot entries)", stage_firmware), ("EFI start-up partition and loaders", stage_esp),
                ("Boot loader (GRUB settings)", stage_loader), ("Kernel and start-up bundle (initramfs)", stage_kernel),
                ("Main disk and the list of disks to open (fstab)", stage_root), ("Start-up services (log of the last start)", stage_services)]
STAGES_PI = [("Boot partition (config.txt, kernel files)", stage_pi_boot), ("Kernel command line (cmdline.txt, root=PARTUUID)", stage_pi_cmdline),
             ("Kernel drivers", stage_kernel), ("Main disk and the list of disks to open (fstab)", stage_root), ("Start-up services (log of the last start)", stage_services)]
STAGES_WIN = [("Firmware start-up list (UEFI boot entries)", stage_firmware), ("Windows start-up files (Boot Manager, BCD)", stage_esp)]
HOWTO = {
    "Firmware start-up list (UEFI boot entries)": "the computer's firmware keeps a list of loaders to try, each pointing at a file on the EFI partition.",
    "EFI start-up partition and loaders": "a small FAT partition holds the first program the firmware runs; EFI/BOOT/ is the spare it uses when the list fails.",
    "Boot loader (GRUB settings)": "GRUB reads grub.cfg to find the kernel and to tell it which disk holds the system.",
    "Kernel and start-up bundle (initramfs)": "the kernel unpacks its initramfs first, which loads the drivers needed to open the main disk.",
    "Main disk and the list of disks to open (fstab)": "the system opens its main disk, then every disk named in /etc/fstab, by ID.",
    "Start-up services (log of the last start)": "systemd starts the services and writes each step to a log; the first failure is the cause.",
    "Boot partition (config.txt, kernel files)": "the Pi's own firmware reads config.txt from the FAT partition and loads the kernel*.img it names.",
    "Kernel command line (cmdline.txt, root=PARTUUID)": "cmdline.txt is handed to the kernel; its root= says which partition holds the system.",
    "Kernel drivers": "the kernel loads its drivers from /lib/modules on the system partition.",
    "Windows start-up files (Boot Manager, BCD)": "the firmware starts Windows Boot Manager, which reads its BCD settings to find Windows.",
}

def check(s, devs, fix):
    stages = STAGES_WIN if s["kind"] == "windows" else STAGES_PI if s.get("pi") else STAGES_LINUX
    first_broken, applied, small, missed = None, 0, [], 0
    for i, (title, fn) in enumerate(stages, 1):
        say(f"[{i}/{len(stages)}] {title}")
        say(f"  (How it works: {HOWTO.get(title, '')})")
        try: probs = fn(s, devs)
        except Exception: log(traceback.format_exc()); say("  WARNING: couldn't check this step (details in the log)"); missed += 1; continue
        for p in probs:
            say(f"  {'BROKEN' if p.critical else 'PROBLEM'}: {p.msg}")
            how(p.why)
            if p.critical and first_broken is None: first_broken = (title, p)
            elif not p.critical: small.append(p)
            if not p.fix: continue
            if not fix: say("  Fix can put this right."); continue
            if p.stage <= 4:   # the security chip can measure everything up to the kernel; fstab and logs it doesn't
                disks = own_disks(devs) if p.stage == 1 or s["kind"] == "windows" else set()
                for x in (s.get("part"), s.get("boot"), s.get("esp")): disks |= disks_of(x["name"], devs) if x else set()
                if not boot_gate(disks | {s["disk"]}): say("  Not fixed, because of the encryption check above."); continue
            try: ok = p.fix()
            except Exception: log(traceback.format_exc()); ok = False
            if ok: fixed(p.fixmsg); applied += 1
            elif ok is None: pass
            else: say("  that fix didn't work; nothing else was changed by it (details in the log)")
    return first_broken, applied, small, missed

def next_step(p, fix):
    """The single best thing to do about the first problem."""
    if fix and p.fix: return p.nxt or "the fix for it wasn't made. The lines above say why"
    if p.fix: return "press Fix. The old files are saved first, and Undo puts them back"
    return p.nxt or "show these lines to someone who knows " + ("Windows" if "Windows" in p.msg else "Linux")

MAC_TYPES = ("7c3457ef-0000-11aa-aa11-00306543ecac", "48465300-0000-11aa-aa11-00306543ecac", "53746f72-6167-11aa-aa11-00306543ecac")
def nothing_found(devs, only_disk):
    """No Linux or Windows was found. Say what is there: a Mac disk or a locked one is not a failed one."""
    prot = protected(devs); mine = [d for d in devs if not (disks_of(d["name"], devs) & set(prot)) and (not only_disk or only_disk in disks_of(d["name"], devs))]
    if any((d.get("fstype") or "").lower() in ("apfs", "hfsplus") or (d.get("parttype") or "") in MAC_TYPES for d in mine):
        say("This is a Mac's disk, and the disk answers. The boot doctor repairs Windows and Linux start-up only.")
        say("Next step: switch the Mac off, start it in macOS Recovery (Intel: hold Command-R; Apple chip: hold the power button), run Disk Utility > First Aid, then Reinstall macOS, which keeps your files."); return
    lock = next((d for d in mine if (d.get("fstype") or "").lower() in ("crypto_luks", "bitlocker")), None)
    if lock:
        say(f"The only system here is on an encrypted disk ({lock['name']}), so its start-up files can't be read.")
        say("Next step: in the rescue system's command line, unlock it with this command (it asks for your password or recovery key), then run the boot doctor again:")
        say(f"  python3 \"{os.path.join(os.path.dirname(os.path.abspath(__file__)), 'encryption.py')}\" gate {lock['name']} read --mode ask"); return
    if any(d.get("type") == "disk" for d in mine):
        say("A disk was found, but no Windows or Linux on it."); say("Next step: run Disk surgeon on it. It looks for lost or damaged parts of the disk without changing anything."); return
    say("No disk was found in this computer, so there's nothing to start. It may have failed or come loose.")
    say("Next step: switch off, reseat the disk or its cable if you can reach it, and try again. Or try the disk in another computer.")

def doctor(only_disk):
    global BRIEF
    say("Boot doctor: finding the stage where start-up stops, from the firmware to the services.")
    if os.geteuid() != 0: say("The boot doctor needs the rescue system's administrator rights (run it with sudo)."); return 1
    fix = MODE == "auto"
    if fix and not have("findmnt"): fix = False; say("This system has no findmnt, so the stick can't be told apart from the computer's disks. Only checking; nothing will be changed.")
    for rnd in range(3):
        devs, systems, esps, piboots, skipped = discover(only_disk)
        if rnd == 0 and skipped: say(f"Not touched: {', '.join(sorted(skipped))}.")
        if not systems: say(""); nothing_found(devs, only_disk); return 1
        total_fixed, broken_any, small, missed = 0, [], [], 0
        BRIEF = rnd > 0
        for s in systems:
            say("")
            if s["kind"] == "unreadable":
                n = s["part"]["name"]
                say(f"== {n}: a Linux file system that won't open ==")
                say("  BROKEN: the main disk couldn't be opened, so nothing after the boot loader can work.")
                how("Linux has to open its main file system read-write to start; damage stops it. Disk surgeon repairs file systems.")
                broken_any.append((n, "Main disk", P(5, "", "", nxt=f"run Disk surgeon on {n}. It repairs file systems and tests every repair on a copy first"))); continue
            where = s["part"]["name"] if s.get("part") else s["disk"]
            say(f"== {s['name']} on {where}{' (Raspberry Pi)' if s.get('pi') else ''} ==")
            fb, n, sm, ms = check(s, devs, fix); total_fixed += n; small += sm; missed += ms
            if fb: broken_any.append((s["name"], *fb))
        BRIEF = False
        M.done()
        if fix and total_fixed and rnd < 2:
            say(""); say("Checking again after those fixes (only problems are shown)..."); continue
        say("")
        if broken_any:
            name, st, p = broken_any[0]
            say(f"RESULT: {name} can't start yet. It stops at: {st}." + (f" ({len(broken_any) - 1} more system{'s' if len(broken_any) > 2 else ''} here also can't start.)" if len(broken_any) > 1 else ""))
            say(f"Next step: {next_step(p, fix)}."); return 1
        names = " and ".join(dict.fromkeys(s["name"] for s in systems))
        if missed: say(f"RESULT: nothing wrong was found with {names}, but {missed} step{'s' if missed > 1 else ''} couldn't be checked, so this isn't a clean bill of health.")
        else: say(f"RESULT: {names} should start now. What was wrong is fixed; Undo puts the old files back." if fix and rnd else f"RESULT: every start-up stage of {names} checks out.")
        if small: say(f"{len(small)} smaller thing{'s' if len(small) > 1 else ''} above (marked PROBLEM) won't stop it starting." + (" Press Fix to put right what can be." if not fix and any(p.fix for p in small) else ""))
        say("Next step: take the stick out and restart. If it still won't start, note exactly where it stops (logo, black screen, a message) and run Hardware detective.")
        return 0
    return 1

def main():
    a = sys.argv[1:]
    disk = None
    if "--disk" in a:
        i = a.index("--disk"); disk = a[i + 1] if i + 1 < len(a) else None; del a[i:i + 2]
        if not disk or not disk.startswith("/dev/"): say("Give the disk as /dev/name, e.g. --disk /dev/sda."); return 1
    if (a[:1] or ["doctor"])[0] == "undo":
        if os.geteuid() != 0: say("Undo needs the rescue system's administrator rights (run it with sudo)."); return 1
        return undo()
    return doctor(disk)

if __name__ == "__main__":
    log(f"---- bootdoctor {' '.join(sys.argv[1:])} MODE={MODE}")
    try: rc = main()
    except KeyboardInterrupt: say("Stopped."); rc = 1
    except Exception:
        log(traceback.format_exc()); say(f"The boot doctor hit something unexpected and stopped; nothing more was changed. Details are in {LOG}"); rc = 2
    finally:
        try: M.done()
        except Exception: pass
    sys.exit(rc)
