#!/usr/bin/env python3
"""Unbrick disk surgeon: rebuilds the disk structures most tools give up on. Linux, Mac (and disk images anywhere).

A disk is layers; the surgeon checks each one from the outside in:
  1 partition table  the disk's table of contents (MBR or GPT). If it's gone, the surgeon scans the disk for
                     file-system "first pages" (and their spare copies) and proposes a rebuilt table
  2 file systems     for each partition:
                       ext2/3/4  superblock (the file system's master record) and its spare copies; e2fsck -b <spare>
                       FAT32     boot sector + spare at sector 6, and the two copies of the FAT (the cluster map)
                       exFAT     boot region + spare at sector 12
                       NTFS      boot sector + spare in the last sector of the partition; ntfsfix for the rest
MODE=scan explains only. MODE=auto also prepares every repair and tests it on a copy. Nothing is written to the
disk until you add --apply and type the confirmation word; the old bytes of everything that changes (and the first
and last MB of the disk for a new table) are saved first, and "undo <folder>" puts them back.

  disksurgeon.py [--apply] [--deep] [--table mbr|gpt] [--work DIR] <disk, partition or image file>
  disksurgeon.py image <disk> <image file>      copy a failing disk to an image first (bad spots become zeros)
  disksurgeon.py undo <backup folder>           put the old bytes back
"""
import os, sys, struct, zlib, uuid, json, time, shutil, subprocess, platform, re, stat, array, traceback

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MB = 1 << 20; SEC = 512
LOGF = None
def say(s=""): print(s, flush=True); log(s)
def log(s):
    if LOGF:
        try:
            with open(LOGF, "a") as f: f.write(time.strftime("%H:%M:%S ") + str(s) + "\n")
        except OSError: pass
def how(s): say(f"  (How it works: {s})")
def run(cmd, t=3600):
    log("run: " + " ".join(cmd))
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace")
        log(f"rc={r.returncode}\n{r.stdout[-4000:]}\n{r.stderr[-2000:]}"); return r.returncode, r.stdout + r.stderr
    except Exception as e: log(f"run failed: {e}"); return 127, ""
def human(n):
    for u in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB": return f"{n:.0f} {u}" if u == "bytes" else f"{n:.1f} {u}"
        n /= 1024

class Stop(Exception): """A plain-English reason to stop."""

# ---------------------------------------------------------------- the disk, read and written in whole sectors
class Disk:
    def __init__(self, path, write=False):
        self.path = path; self.bad = 0
        if OS == "Darwin" and re.fullmatch(r"/dev/disk\d+(s\d+)?", path): path = path.replace("/dev/disk", "/dev/rdisk")
        self.fd = os.open(path, (os.O_RDWR if write else os.O_RDONLY) | getattr(os, "O_BINARY", 0))
        self.is_dev = stat.S_ISBLK(os.fstat(self.fd).st_mode) or stat.S_ISCHR(os.fstat(self.fd).st_mode)
        self.size = os.lseek(self.fd, 0, os.SEEK_END)
        if not self.size and self.is_dev and OS == "Darwin":
            import fcntl
            bs = struct.unpack("I", fcntl.ioctl(self.fd, 0x40046418, b"\0" * 4))[0]
            n = struct.unpack("Q", fcntl.ioctl(self.fd, 0x40086419, b"\0" * 8))[0]; self.size = bs * n
    def read(self, off, n):
        if off < 0 or off >= self.size: return b""
        a = off - off % SEC; e = min(self.size, -(-(off + n) // SEC) * SEC)
        os.lseek(self.fd, a, 0); buf = b""
        while len(buf) < e - a:
            try: c = os.read(self.fd, e - a - len(buf))
            except OSError: c = b"\0" * min(SEC, e - a - len(buf)); self.bad += len(c); os.lseek(self.fd, a + len(buf) + len(c), 0)   # unreadable: zeros
            if not c: break
            buf += c
        return buf[off - a: off - a + n]
    def write(self, off, data):
        assert off % SEC == 0 and len(data) % SEC == 0
        os.lseek(self.fd, off, 0); mv = memoryview(data)
        while mv: mv = mv[os.write(self.fd, mv):]
        os.fsync(self.fd)
    def close(self): os.close(self.fd)

# ---------------------------------------------------------------- recognising a file system's first page
def le(b, o, n): return int.from_bytes(b[o:o + n], "little")
def be(b, o, n): return int.from_bytes(b[o:o + n], "big")

def fat_bpb(b):
    """FAT boot sector -> dict, or None if it isn't a sane one."""
    if len(b) < SEC or b[510:512] != b"\x55\xaa" or b[0] not in (0xEB, 0xE9): return None
    bps, spc, res, nf, rootent, t16, media, fs16 = le(b, 11, 2), b[13], le(b, 14, 2), b[16], le(b, 17, 2), le(b, 19, 2), b[21], le(b, 22, 2)
    if bps not in (512, 1024, 2048, 4096) or spc == 0 or spc & (spc - 1) or res == 0 or nf not in (1, 2): return None
    total = t16 or le(b, 32, 4); fatsz = fs16 or le(b, 36, 4)
    if not total or not fatsz: return None
    rootsec = (rootent * 32 + bps - 1) // bps; first_data = res + nf * fatsz + rootsec
    if first_data >= total: return None
    clusters = (total - first_data) // spc
    kind = "FAT12" if clusters < 4085 else "FAT16" if clusters < 65525 else "FAT32"
    if (kind == "FAT32") != (fs16 == 0): return None
    return dict(kind=kind, bps=bps, spc=spc, res=res, nfats=nf, total=total, fatsz=fatsz, media=media, clusters=clusters,
                size=total * bps, rootclus=le(b, 44, 4) if kind == "FAT32" else 0, label=(b[71:82] if kind == "FAT32" else b[43:54]).decode("latin-1").strip())

def exfat_csum(region, bps):
    c = 0
    for i, x in enumerate(region[:11 * bps]):
        if i in (106, 107, 112): continue
        c = (((c << 31) | (c >> 1)) + x) & 0xFFFFFFFF
    return c

def exfat_ok(region):
    """12-sector exFAT boot region -> (bytes per sector, size) if valid incl. checksum."""
    b = region
    if len(b) < 512 or b[3:11] != b"EXFAT   " or b[510:512] != b"\x55\xaa": return None
    bps = 1 << b[108] if 9 <= b[108] <= 12 else 0
    if not bps or len(b) < 12 * bps: return None
    want = exfat_csum(b, bps)
    if any(le(b, 11 * bps + i, 4) != want for i in range(0, bps, 4)): return None
    return bps, le(b, 72, 8) * bps

def ntfs_bs(b):
    if len(b) < SEC or b[3:11] != b"NTFS    " or b[510:512] != b"\x55\xaa": return None
    bps = le(b, 11, 2)
    if bps not in (512, 1024, 2048, 4096) or not b[13]: return None
    return dict(bps=bps, total=le(b, 0x28, 8), size=(le(b, 0x28, 8) + 1) * bps)

def ext_sb(b):
    """1024-byte ext superblock -> dict, or None."""
    if len(b) < 1024 or le(b, 56, 2) != 0xEF53: return None
    lg = le(b, 24, 4)
    if lg > 6: return None
    bs = 1024 << lg; blocks = le(b, 4, 4) | ((le(b, 0x150, 4) << 32) if le(b, 0x60, 4) & 0x80 else 0)
    bpg = le(b, 32, 4)
    if not blocks or not bpg: return None
    return dict(bs=bs, blocks=blocks, bpg=bpg, first=le(b, 20, 4), group=le(b, 0x5A, 2), size=blocks * bs,
                kind="ext4" if le(b, 0x60, 4) & 0x40 else "ext3" if le(b, 0x5C, 4) & 4 else "ext2", label=b[0x78:0x88].split(b"\0")[0].decode("latin-1"))

def identify(chunk):
    """What file system starts here (judging by its first page)? -> (kind, size, label) or None."""
    n = ntfs_bs(chunk)
    if n: return "NTFS", n["size"], ""
    e = exfat_ok(chunk[:12 * 4096])
    if e: return "exFAT", e[1], ""
    f = fat_bpb(chunk)
    if f: return f["kind"], f["size"], f["label"]
    s = ext_sb(chunk[1024:2048])
    if s: return s["kind"], s["size"], s["label"]
    if chunk[1024:1026] in (b"H+", b"HX"): return "HFS+", be(chunk, 1024 + 40, 4) * be(chunk, 1024 + 44, 4), ""
    if chunk[32:36] == b"NXSB": return "APFS", le(chunk, 36, 4) * le(chunk, 40, 8), ""
    return None

def foreign(d, start):
    """Healthy things the surgeon can't rebuild (and must not mistake for a lost FAT, NTFS or ext) -> name, or ''."""
    b = d.read(start, 72 * 1024)
    if b[:6] == b"LUKS\xba\xbe": return "a Linux encrypted volume (LUKS)"
    if b[3:11] == b"-FVE-FS-": return "a BitLocker encrypted volume"
    if any(b[i * SEC:i * SEC + 8] == b"LABELONE" for i in range(4)): return "a Linux volume group (LVM)"
    if b[4096:4100] == b"\xfc\x4e\x2b\xa9" or b[:4] == b"\xfc\x4e\x2b\xa9": return "part of a RAID set"
    if b[65536 + 64:65536 + 72] == b"_BHRfS_M": return "a btrfs file system"
    if b[:4] == b"XFSB": return "an XFS file system"
    if b[1024:1028] == b"\x10\x20\xf5\xf2": return "an F2FS file system"
    if b[4086:4096] in (b"SWAPSPACE2", b"SWAP-SPACE"): return "Linux swap space"
    if b[32769:32774] == b"CD001": return "a disc image"
    return ""

WHAT = {"NTFS": "the Windows file system", "exFAT": "the file system on most memory cards and big USB sticks",
        "FAT32": "the simple file system on USB sticks, cameras and boot partitions", "FAT16": "an older FAT file system",
        "FAT12": "a tiny FAT file system", "ext2": "a Linux file system", "ext3": "a Linux file system", "ext4": "the Linux file system",
        "HFS+": "the older Mac file system", "APFS": "the Mac file system"}

# ---------------------------------------------------------------- partition tables
def parse_mbr(s0):
    if s0[510:512] != b"\x55\xaa": return None
    parts = []
    for i in range(4):
        e = s0[446 + 16 * i: 462 + 16 * i]
        if e[4] and le(e, 12, 4): parts.append(dict(type=e[4], start=le(e, 8, 4) * SEC, size=le(e, 12, 4) * SEC))
    if not parts and ntfs_bs(s0) or fat_bpb(s0): return None     # a boot sector of a whole-disk file system, not a table
    return parts

def parse_gpt(d, lba):
    h = d.read(lba * SEC, SEC)
    if h[:8] != b"EFI PART": return None
    hs = le(h, 12, 4)
    if not 92 <= hs <= SEC or zlib.crc32(h[:16] + b"\0" * 4 + h[20:hs]) != le(h, 16, 4): return None
    ent_lba, n, es = le(h, 72, 8), le(h, 80, 4), le(h, 84, 4)
    if es < 128 or n > 4096: return None
    ents = d.read(ent_lba * SEC, n * es)
    if zlib.crc32(ents) != le(h, 88, 4): return dict(header=h, entries=None)
    parts = []
    for i in range(n):
        e = ents[i * es:(i + 1) * es]
        if e[:16] != b"\0" * 16: parts.append(dict(type=str(uuid.UUID(bytes_le=e[:16])).upper(), start=le(e, 32, 8) * SEC, size=(le(e, 40, 8) - le(e, 32, 8) + 1) * SEC))
    return dict(header=h, entries=ents, parts=parts, n=n, es=es)

def gpt_header(disk_guid, my, alt, first, last, ent_lba, n, es, ents_crc):
    h = bytearray(92)
    h[0:8] = b"EFI PART"; h[8:12] = (0x10000).to_bytes(4, "little"); h[12:16] = (92).to_bytes(4, "little")
    for o, v in ((24, my), (32, alt), (40, first), (48, last), (72, ent_lba)): h[o:o + 8] = v.to_bytes(8, "little")
    h[56:72] = disk_guid; h[80:84] = n.to_bytes(4, "little"); h[84:88] = es.to_bytes(4, "little"); h[88:92] = ents_crc.to_bytes(4, "little")
    h[16:20] = zlib.crc32(bytes(h)).to_bytes(4, "little")
    return bytes(h) + b"\0" * (SEC - 92)

def protective_mbr(nsec):
    m = bytearray(SEC); e = bytearray(16)
    e[1:4] = b"\x00\x02\x00"; e[4] = 0xEE; e[5:8] = b"\xff\xff\xff"; e[8:12] = (1).to_bytes(4, "little")
    e[12:16] = min(nsec - 1, 0xFFFFFFFF).to_bytes(4, "little"); m[446:462] = e; m[510:512] = b"\x55\xaa"; return bytes(m)

GPT_TYPE = {"NTFS": "EBD0A0A2-B9E5-4433-87C0-68B6B72699C7", "exFAT": "EBD0A0A2-B9E5-4433-87C0-68B6B72699C7",
            "FAT32": "EBD0A0A2-B9E5-4433-87C0-68B6B72699C7", "FAT16": "EBD0A0A2-B9E5-4433-87C0-68B6B72699C7", "FAT12": "EBD0A0A2-B9E5-4433-87C0-68B6B72699C7",
            "ext2": "0FC63DAF-8483-4772-8E79-3D69D8477DE4", "ext3": "0FC63DAF-8483-4772-8E79-3D69D8477DE4", "ext4": "0FC63DAF-8483-4772-8E79-3D69D8477DE4",
            "HFS+": "48465300-0000-11AA-AA11-00306543ECAC", "APFS": "7C3457EF-0000-11AA-AA11-00306543ECAC"}
MBR_TYPE = {"NTFS": 0x07, "exFAT": 0x07, "FAT32": 0x0C, "FAT16": 0x0E, "FAT12": 0x01, "ext2": 0x83, "ext3": 0x83, "ext4": 0x83, "HFS+": 0xAF, "APFS": 0xAF}

def build_gpt(nsec, parts):
    n, es = 128, 128; ents = bytearray(n * es)
    for i, p in enumerate(parts):
        e = bytearray(es)
        e[0:16] = uuid.UUID(GPT_TYPE[p["kind"]]).bytes_le; e[16:32] = uuid.uuid4().bytes_le
        e[32:40] = (p["start"] // SEC).to_bytes(8, "little"); e[40:48] = ((p["start"] + p["size"]) // SEC - 1).to_bytes(8, "little")
        e[56:56 + 72] = (p.get("label") or p["kind"])[:36].encode("utf-16-le").ljust(72, b"\0"); ents[i * es:(i + 1) * es] = e
    ents = bytes(ents); crc = zlib.crc32(ents); g = uuid.uuid4().bytes_le; last = nsec - 1
    return [(0, protective_mbr(nsec)), (SEC, gpt_header(g, 1, last, 34, last - 33, 2, n, es, crc)), (2 * SEC, ents),
            ((last - 32) * SEC, ents), (last * SEC, gpt_header(g, last, 1, 34, last - 33, last - 32, n, es, crc))]

def build_mbr(old_s0, parts):
    m = bytearray(old_s0[:SEC].ljust(SEC, b"\0"))   # keeps the boot code (first 440 bytes)
    m[446:510] = b"\0" * 64
    for i, p in enumerate(parts):
        e = bytearray(16); e[1:4] = e[5:8] = b"\xfe\xff\xff"; e[4] = MBR_TYPE[p["kind"]]
        e[8:12] = (p["start"] // SEC).to_bytes(4, "little"); e[12:16] = (p["size"] // SEC).to_bytes(4, "little"); m[446 + 16 * i:462 + 16 * i] = e
    if not any(m[446 + 16 * i] == 0x80 for i in range(4)) and parts and parts[0]["kind"] == "NTFS": m[446] = 0x80   # Windows boots from the active one
    m[510:512] = b"\x55\xaa"; return [(0, bytes(m))]

# ---------------------------------------------------------------- scanning a disk for lost file systems
def scan_disk(d, deep=False):
    """Every place a file system starts (found by its first page, or by a spare copy) -> list of candidates."""
    found = {}
    def add(start, kind, size, how_, label="", primary=True):
        if start < 0 or size <= 0 or start + size > d.size + MB or start % SEC: return
        c = found.get(start)
        if not c or (primary and not c["primary"]): found[start] = dict(start=start, kind=kind, size=size, how=how_, label=label, primary=primary)
    step = 4096 if deep else MB
    offs = list(range(0, d.size, step)) + [63 * SEC]
    t0 = time.time()
    for k, o in enumerate(offs):
        if time.time() - t0 > 20 and k % 2000 == 0: say(f"  ... {100 * o // max(1, d.size)}% scanned")
        ch = d.read(o, 48 * 1024)
        r = identify(ch)
        if r: add(o, r[0], r[1], "its first page", r[2])
        else:
            f6 = fat_bpb(ch[6 * SEC:7 * SEC])                    # FAT32 keeps a spare boot sector at sector 6
            if f6 and f6["kind"] == "FAT32": add(o, "FAT32", f6["size"], "the spare boot sector at sector 6", f6["label"], False)
            if ch[12 * SEC + 3:12 * SEC + 11] == b"EXFAT   ":   # exFAT keeps a spare boot region at sector 12
                e = exfat_ok(ch[12 * SEC:24 * SEC] if ch[12 * SEC + 108] == 9 else d.read(o + 12 * (1 << ch[12 * SEC + 108]), 12 * 4096))
                if e: add(o, "exFAT", e[1], "the spare boot region at sector 12", "", False)
        s = ext_sb(ch[0:1024])                                   # ext keeps spare superblocks at the start of some groups
        if s and s["group"]:
            add(o - (s["group"] * s["bpg"] + s["first"]) * s["bs"], s["kind"], s["size"], f"a spare superblock (group {s['group']})", s["label"], False)
        tail = d.read(o + step - SEC, SEC)                       # NTFS keeps a spare boot sector in its last sector
        n = ntfs_bs(tail)
        if n: add(o + step - SEC - n["total"] * n["bps"], "NTFS", n["size"], "the spare boot sector at its end", "", False)
    out, end = [], 0
    for c in sorted(found.values(), key=lambda c: (c["start"], not c["primary"])):
        if c["start"] < end:                                     # overlaps one we already have: a copy inside it, not a partition
            log(f"overlap, skipped: {c}"); continue
        out.append(c); end = c["start"] + c["size"]
    return [c for c in out if c["start"] > 0 or len(out) == 1]

# ---------------------------------------------------------------- repairs: a list of (offset, new bytes) plus a test
class Plan:
    def __init__(self): self.writes, self.notes, self.extra_backup = [], [], []
    def add(self, why, writes): self.notes.append(why); self.writes += writes

def ext_backups(d, start, size, quick=False):
    """Spare superblocks: where mke2fs puts them (groups 1 and powers of 3, 5, 7), then a scan for the magic."""
    out = []
    for bs in (4096, 1024, 2048):
        bpg, first = 8 * bs, (1 if bs == 1024 else 0)
        groups = sorted({1} | {p ** k for p in (3, 5, 7) for k in range(1, 40) if p ** k * bpg * bs < size})
        for g in groups:
            blk = g * bpg + first; s = ext_sb(d.read(start + blk * bs, 1024))
            if s and s["bs"] == bs and s["group"] == g: out.append((blk, bs, s))
        if out: return out
    if quick: return out
    for o in range(start, min(start + size, start + 256 * MB), 1024):   # odd layouts: look for the magic itself
        s = ext_sb(d.read(o, 1024))
        if s and s["group"] and (o - start) % s["bs"] == 0: out.append(((o - start) // s["bs"], s["bs"], s))
        if len(out) >= 3: break
    return out

def fat_entries(raw, kind):
    if kind == "FAT32": a = array.array("I"); a.frombytes(raw[:len(raw) // 4 * 4]); return [x & 0x0FFFFFFF for x in a] if len(a) < 4000000 else a
    if kind == "FAT16": a = array.array("H"); a.frombytes(raw[:len(raw) // 2 * 2]); return a
    out = []
    for i in range(0, len(raw) - 2, 3):
        v = raw[i] | raw[i + 1] << 8 | raw[i + 2] << 16; out += [v & 0xFFF, v >> 12]
    return out

def fat_score(raw, f):
    """How damaged a FAT copy looks: pointers outside the disk, chains that run into free clusters, a wrong first entry."""
    e = fat_entries(raw, f["kind"]); top = f["clusters"] + 2
    eoc = {"FAT32": 0x0FFFFFF7, "FAT16": 0xFFF7, "FAT12": 0xFF7}[f["kind"]]; mask = {"FAT32": 0x0FFFFFFF, "FAT16": 0xFFFF, "FAT12": 0xFFF}[f["kind"]]
    bad = 0 if (e[0] & mask & 0xFF) == f["media"] else 10 ** 6
    n = min(len(e), top)
    for i in range(2, n):
        v = e[i] & mask
        if v == 0 or v >= eoc: continue
        if v < 2 or v >= top: bad += 1
        elif (e[v] & mask) == 0: bad += 1
    if f["kind"] == "FAT32" and f["rootclus"] < n and (e[f["rootclus"]] & mask) == 0: bad += 1000
    return bad

def check_fs(d, start, size, kind_hint, plan, fix):
    """Looks at one file system's master records and their spares; adds the repairs it needs to the plan."""
    ch = d.read(start, 48 * 1024); r = identify(ch); kind = r[0] if r else kind_hint
    other = "" if r else foreign(d, start)
    if other: say(f"  at {human(start)}: {other}. The surgeon doesn't repair these, so it is left alone."); return None
    if not kind:
        for o in range(start + size - SEC, max(start, start + size - 8 * MB), -SEC):
            n = ntfs_bs(d.read(o, SEC))
            if n and start + n["total"] * n["bps"] == o: kind = "NTFS"; break
    if not kind and ext_backups(d, start, size, quick=True): kind = "ext4"
    tag = f"{kind or 'unknown'} at {human(start)}"
    if kind and kind.startswith("FAT") or (not r and fat_bpb(ch[6 * SEC:7 * SEC])):
        f = fat_bpb(ch[:SEC]); spare = fat_bpb(ch[6 * SEC:7 * SEC])
        say(f"  {tag}: FAT. The boot sector (the first page, saying how the file system is laid out) {'is fine' if f else 'is DAMAGED'}.")
        how("FAT32 keeps a spare boot sector at sector 6; FAT12/16 have none.")
        if not f and spare and spare["kind"] == "FAT32":
            w = [(start, ch[6 * SEC:7 * SEC])]           # the spare FSInfo (sector 7) is older, so it's only used if sector 1 is gone too
            if ch[SEC:SEC + 4] != b"RRaA": w.append((start + SEC, ch[7 * SEC:8 * SEC]))
            if ch[3 * SEC - 2:3 * SEC] != b"\x55\xaa": w.append((start + 2 * SEC, ch[8 * SEC:9 * SEC]))
            plan.add(f"{tag}: restore the boot sector from its spare at sector 6", w); f = spare
        elif not f: say("  no usable spare boot sector, so this one can't be rebuilt safely. Copy files off with PhotoRec (on the stick)."); return
        elif f["kind"] == "FAT32" and not spare and fix and f["bps"] == SEC and f["res"] > 6 and le(ch, 50, 2) == 6:   # only where this file system keeps its spare
            plan.add(f"{tag}: refresh the out-of-date spare boot sector from the good one", [(start + 6 * SEC, ch[:SEC])])
        say(f"  The FAT (the map of which clusters belong to which file) has {f['nfats']} cop{'ies' if f['nfats'] > 1 else 'y'}.")
        how("Windows keeps two identical copies; if they differ, the one with broken chains is rebuilt from the other.")
        if f["nfats"] == 2:
            fl = f["fatsz"] * f["bps"]; a0 = start + f["res"] * f["bps"]
            c1, c2 = d.read(a0, fl), d.read(a0 + fl, fl)
            if c1 == c2: say("  ok: both FAT copies match")
            else:
                s1, s2 = fat_score(c1, f), fat_score(c2, f); log(f"FAT scores {s1} {s2}")
                if s1 == s2: say("  the two FAT copies differ but look equally healthy, so neither is overwritten. fsck can decide later.")
                else:
                    good, bad_i, src = (c2, 1, a0 + fl) if s2 < s1 else (c1, 2, a0)
                    dst = a0 if bad_i == 1 else a0 + fl
                    w = [(dst + o, good[o:o + 64 * 1024]) for o in range(0, fl, 64 * 1024) if good[o:o + 64 * 1024] != (c1 if bad_i == 1 else c2)[o:o + 64 * 1024]]
                    say(f"  DAMAGED: FAT copy {bad_i} is broken (broken chains or a wrong first entry); copy {3 - bad_i} looks right.")
                    plan.add(f"{tag}: rebuild FAT copy {bad_i} from copy {3 - bad_i}", w)
        return "FAT"
    if kind == "exFAT" or (not r and ch[12 * SEC + 3:12 * SEC + 11] == b"EXFAT   "):
        p, b = exfat_ok(ch[:24 * 1024]), None
        bps = 1 << ch[108] if 9 <= ch[108] <= 12 else 1 << ch[12 * SEC + 108] if 9 <= ch[12 * SEC + 108] <= 12 else 512
        b = exfat_ok(d.read(start + 12 * bps, 12 * bps))
        say(f"  {tag}: exFAT. The boot region (the first 12 sectors, with a checksum) {'is fine' if p else 'is DAMAGED'}.")
        how("exFAT keeps a complete spare boot region right after it, at sector 12.")
        if not p and b: plan.add(f"{tag}: restore the boot region from its spare", [(start, d.read(start + 12 * bps, 12 * bps))])
        elif p and not b and fix: plan.add(f"{tag}: refresh the damaged spare boot region", [(start + 12 * bps, d.read(start, 12 * bps))])
        elif not p: say("  the spare is damaged too, so this one can't be rebuilt safely. Copy files off with PhotoRec."); return
        return "exFAT"
    if kind == "NTFS":
        p = ntfs_bs(ch[:SEC]); spare_at = None
        say(f"  {tag}: NTFS. The boot sector (the first page, saying where the master file table is) {'is fine' if p else 'is DAMAGED'}.")
        how("NTFS keeps a spare copy of its boot sector in the very last sector of the partition.")
        for o in [start + size - SEC] + list(range(start + size - SEC, max(start, start + size - 8 * MB), -SEC)):
            n = ntfs_bs(d.read(o, SEC))
            if n and start + n["total"] * n["bps"] == o: spare_at = o; break
        if not p and spare_at: plan.add(f"{tag}: restore the boot sector from its spare at the end", [(start, d.read(spare_at, SEC))]); return "NTFS!"
        if p and not spare_at and fix and p["size"] <= size: plan.add(f"{tag}: refresh the missing spare boot sector", [(start + p["total"] * p["bps"], ch[:SEC])])
        if not p and not spare_at: say("  no spare found either, so this one can't be rebuilt safely. TestDisk (on the stick) can search deeper."); return
        return "NTFS"
    if kind and kind.startswith("ext"):
        s = ext_sb(ch[1024:2048])
        say(f"  {tag}: Linux ext. The superblock (the master record: sizes, where everything is) {'is fine' if s else 'is DAMAGED'}.")
        how("ext keeps spare superblocks at the start of block groups 1, 3, 5, 7, 9, 25, 27...; e2fsck -b uses one to rebuild the rest.")
        if s: return "ext"
        bk = ext_backups(d, start, size)
        if not bk: say("  no spare superblock found, so it can't be rebuilt. TestDisk/PhotoRec (on the stick) can still copy files off."); return
        say(f"  found {len(bk)} spare superblock(s), first at block {bk[0][0]} (block size {bk[0][1]})")
        plan.notes.append(f"{tag}: rebuild with e2fsck -b {bk[0][0]} (tested on a copy first)"); plan.copyfix = getattr(plan, "copyfix", []) + [("ext", start, size, bk[0])]
        return "ext!"
    if kind in ("HFS+", "APFS"):
        say(f"  {tag}: {kind}. Surgeon only rebuilds its table entry; for the inside, use Disk Utility's First Aid on a Mac."); return kind
    say(f"  at {human(start)}: no file system recognised (or it's encrypted)."); return None

# ---------------------------------------------------------------- testing a repair on a copy, then the diff
def sparse_copy(d, start, size, dst):
    with open(dst, "wb") as f:
        for o in range(0, size, 4 * MB):
            b = d.read(start + o, min(4 * MB, size - o))
            if b.count(0) == len(b): f.seek(len(b), 1)
            else: f.write(b)
        f.truncate(size)

def copy_repair(d, plan, item, work, fix):
    kind, start, size, bk = item
    if not shutil.which("e2fsck"): say("  e2fsck isn't available here. Run Unbrick on Linux (or the stick's SystemRescue) for this step."); return False
    if shutil.disk_usage(work).free < size + 64 * MB:
        say(f"  not enough free space in {work} for a {human(size)} working copy. Add --work <folder on a bigger disk>."); return False
    img = os.path.join(work, f"copy-{start}.img")
    say(f"  making a working copy ({human(size)}) so the original is not touched while testing...")
    sparse_copy(d, start, size, img)
    with open(img, "r+b") as f:                    # other repairs already planned for this range go into the copy too
        for o, data in plan.writes:
            if start <= o < start + size: f.seek(o - start); f.write(data)
    rc, out = run(["e2fsck", "-fy", "-b", str(bk[0]), "-B", str(bk[1]), img])
    rc2, out2 = run(["e2fsck", "-fn", img])
    if rc2 not in (0, ) : say(f"  e2fsck could not make the copy clean (code {rc}/{rc2}); details are in the log."); os.remove(img); return False
    say(f"  TESTED: e2fsck -b {bk[0]} rebuilt the copy and a second check finds it clean.")
    n = 0
    with open(img, "rb") as f:
        for o in range(0, size, MB):
            new = f.read(min(MB, size - o)); old = d.read(start + o, len(new))
            if new != old:
                for k in range(0, len(new), 4096):
                    if new[k:k + 4096] != old[k:k + 4096]: plan.writes.append((start + o + k, new[k:k + 4096])); n += 1
    plan.notes.append(f"  ({n} blocks of 4 KB change)"); os.remove(img); return True

# ---------------------------------------------------------------- safety
def refuse_unsafe(path):
    real = os.path.realpath(path)
    if not real.startswith("/dev/"): return
    base = os.path.basename(real); rc, mounts = run(["mount"], 30)
    if OS == "Darwin": whole = re.match(r"r?(disk\d+)", base).group(1) if re.match(r"r?disk\d+", base) else base
    else: whole = (run(["lsblk", "-ndo", "PKNAME", real], 30)[1].strip() or base)
    def disk_of(p):
        if OS == "Darwin":
            m = re.search(r"Part of Whole:\s+(\S+)", run(["diskutil", "info", p], 30)[1]); return m.group(1) if m else ""
        r = run(["lsblk", "-no", "PKNAME", run(["findmnt", "-no", "SOURCE", p], 30)[1].strip()], 30)[1].strip().splitlines()
        return r[0] if r else ""
    sysd = disk_of("/"); stickd = disk_of(STICK) if os.path.isdir(STICK) else ""
    if OS == "Darwin" and sysd:      # APFS: the system is a synthesized disk; find the physical store
        m = re.search(r"APFS Physical Store:\s+(\S+)", run(["diskutil", "info", sysd], 30)[1]); sysd = re.sub(r"s\d+$", "", m.group(1)) if m else sysd
    try:      # the drive tools see through encryption, LVM, RAID and swap, which "mount" doesn't show
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import drivetools as dt
        dt.STICK = STICK; dd = dt.find_disk(real)[0]
    except Exception as e: log(f"drivetools: {e}"); dd = None
    if dd and dd.system: whole = sysd = dd.name
    if dd and dd.stick: whole = stickd = dd.name
    if whole and whole == sysd: raise Stop("That's the disk this computer is running from. Start the computer from the Unbrick stick and work on it from there, or image it first.")
    if whole and whole == stickd: raise Stop("That's the Unbrick stick itself. Pick the broken disk instead.")
    if re.search(rf"^/dev/r?{re.escape(whole)}(p?\d+|s\d+)*\s", mounts, re.M):
        raise Stop("Part of that disk is mounted (open). Eject/unmount its volumes first, so nothing writes to it while it's repaired.")
    if dd and dd.busy: raise Stop(f"That disk is being used by this computer: {'; '.join(dd.busy)}. Nothing was written.")

def look(path):
    """A fingerprint of a disk (size, first and last MB): names like sdb move to another disk after replugging."""
    d = Disk(path)
    try: return d.size, zlib.crc32(d.read(0, MB)), zlib.crc32(d.read(max(0, d.size - MB), MB))
    finally: d.close()

def describe(path):
    if not path.startswith("/dev/"): return path
    try: import drivetools as dt; return f"{path} ({dt.find_disk(os.path.realpath(path))[0].desc()})"
    except Exception: return f"{path} ({human(look(path)[0])})"

def confirm(word, what):
    say(""); say(f"This will rewrite {what}. The old bytes are saved first and 'undo' can put them back.")
    say(f"Type {word} and press Enter to go ahead (anything else cancels):")
    try: ans = sys.stdin.readline().strip()
    except Exception: ans = ""
    if ans != word: raise Stop("Cancelled; nothing was written.")

def save_and_write(target, writes, bdir, extra):
    """Saves the old bytes of every region (and the extra regions) into bdir, then writes. Returns the backup folder."""
    os.makedirs(bdir, exist_ok=True); d = Disk(target, write=True); man = dict(target=os.path.realpath(target), size=d.size, regions=[], extra=[])
    with open(os.path.join(bdir, "old-bytes.bin"), "wb") as f:
        for o, data in writes:
            man["regions"].append([o, len(data), f.tell(), zlib.crc32(data)]); f.write(d.read(o, len(data)))
        f.flush(); os.fsync(f.fileno())
    for name, o, n in extra:
        with open(os.path.join(bdir, name), "wb") as f: f.write(d.read(o, n))
        man["extra"].append([name, o, n])
    with open(os.path.join(bdir, "undo.json"), "w") as f: json.dump(man, f); f.flush(); os.fsync(f.fileno())
    for o, data in writes:
        pad = (-len(data)) % SEC; d.write(o, data + d.read(o + len(data), pad) if pad else data)
    d.close(); return bdir

def undo(bdir):
    man = json.load(open(os.path.join(bdir, "undo.json")))
    t = man["target"]; refuse_unsafe(t); d = Disk(t)
    if d.size != man["size"]: raise Stop("That disk isn't the same size as the one this backup came from, so the undo is refused.")
    with open(os.path.join(bdir, "old-bytes.bin"), "rb") as f:      # each spot must hold what the repair wrote (or already the old bytes)
        for r in man["regions"]:
            f.seek(r[2]); now = d.read(r[0], r[1])
            if len(r) > 3 and zlib.crc32(now) != r[3] and now != f.read(r[1]):
                raise Stop("That isn't the disk this backup came from, or it has been used since the repair. Putting the old bytes back would damage it, so the undo is refused.")
    d.close(); seen = look(t); confirm("UNDO", describe(t)); refuse_unsafe(t)
    if look(t) != seen: raise Stop(f"{t} is a different disk now, or it changed. Nothing was written.")
    d = Disk(t, write=True)
    with open(os.path.join(bdir, "old-bytes.bin"), "rb") as f:
        for r in reversed(man["regions"]):
            o, n, fo = r[:3]; f.seek(fo); data = f.read(n); pad = (-n) % SEC; d.write(o, data + d.read(o + n, pad) if pad else data)
    d.close(); say(f"Undone: the old bytes are back on {t}."); return 0

# ---------------------------------------------------------------- the survey
def lbl(c): return ' "' + c['label'] + '"' if c.get('label') else ''

def survey(target, args, fix):
    d = Disk(target); plan = Plan(); nsec = d.size // SEC
    say(f"Disk surgeon: {target} ({human(d.size)})"); log(f"args={args}")
    say(""); say("[1/3] Partition table")
    how("the first sector (MBR) or sectors 1-33 plus a spare copy at the very end (GPT) list where each partition starts.")
    s0 = d.read(0, SEC); mbr = parse_mbr(s0); g1 = parse_gpt(d, 1); g2 = parse_gpt(d, nsec - 1) if nsec > 34 else None
    parts = None; whole_fs = identify(d.read(0, 48 * 1024))
    if d.read(4096, 8) == b"EFI PART" and not g1: d.close(); raise Stop("This disk counts in 4 KB sectors, which the surgeon can't repair safely yet. Use TestDisk (on the stick). Nothing was written.")
    other = "" if whole_fs or g1 or mbr else foreign(d, 0)
    if other:
        say(f"  no table: the whole disk is {other}. That's not damage, and the surgeon doesn't repair these, so it is left alone."); d.close(); return plan, d
    if whole_fs and not (mbr and any(p["type"] == 0xEE for p in mbr)):
        say(f"  no table: the whole {'disk' if not args.get('part') else 'partition'} is one {whole_fs[0]} file system (that's normal for a partition, an image of one, or some USB sticks).")
        parts = [dict(start=0, size=d.size, kind=whole_fs[0])]
    elif g1 and g1.get("entries"):
        say(f"  ok: GPT with {len(g1['parts'])} partition(s)"); parts = g1["parts"]
        if not (g2 and g2.get("entries")): say("  the spare GPT at the end of the disk is missing; it can be rewritten from the good one.")
        h = g1["header"]; ents = g1["entries"]; last = nsec - 1; el = last - len(ents) // SEC
        if not (g2 and g2.get("entries")) and le(h, 48, 8) >= el: say("  ...but the disk looks smaller than when the table was made, so there's no safe room for it. Left alone.")
        elif not (g2 and g2.get("entries")) and fix:
            plan.add("rewrite the spare GPT at the end of the disk", [(el * SEC, ents), (last * SEC, gpt_header(h[56:72], last, 1, le(h, 40, 8), le(h, 48, 8), el, g1["n"], g1["es"], le(h, 88, 4)))])
    elif g2 and g2.get("entries"):
        say(f"  DAMAGED: the main GPT is gone but the spare at the end of the disk is intact ({len(g2['parts'])} partition(s)).")
        how("the spare is a mirror image, so the main one can be rebuilt exactly, names and IDs included.")
        h = g2["header"]; ents = g2["entries"]
        plan.add("rebuild the main GPT from its spare at the end of the disk",
                 ([(0, protective_mbr(nsec))] if not mbr else []) + [(SEC, gpt_header(h[56:72], 1, nsec - 1, le(h, 40, 8), le(h, 48, 8), 2, g2["n"], g2["es"], le(h, 88, 4))), (2 * SEC, ents)])
        parts = g2["parts"]
    elif mbr and not any(p["type"] == 0xEE for p in mbr):
        say(f"  ok: MBR with {len(mbr)} partition(s)"); parts = mbr
    if parts is None:
        say("  LOST: there is no readable partition table, so the computer sees an empty disk. The files are usually all still there.")
        say("  Scanning the disk for the first pages of file systems (and their spare copies)...")
        how("every file system starts with a recognisable page (NTFS, FAT, exFAT, ext, HFS+, APFS), and most keep a spare one elsewhere.")
        cands = scan_disk(d, args.get("deep"))
        if not cands: say("  nothing recognisable found. Try --deep, or PhotoRec (on the stick) to pull files out by type."); d.close(); return plan, d
        for i, c in enumerate(cands, 1):
            say(f"  found {i}: {c['kind']} ({WHAT.get(c['kind'], '')}) at {human(c['start'])}, size {human(c['size'])}{lbl(c)}, via {c['how']}")
        use_gpt = args.get("table") == "gpt" or (args.get("table") != "mbr" and (len(cands) > 4 or nsec > 0xFFFFFFFF or (g1 or g2) is not None
                  or (mbr and any(p["type"] == 0xEE for p in mbr)) or any(c["kind"] in ("APFS", "HFS+") for c in cands)))
        if use_gpt and any(c["start"] < 34 * SEC or c["start"] + c["size"] > (nsec - 33) * SEC for c in cands): use_gpt = False
        if len(cands) == 1 and cands[0]["start"] == 0:       # a partition (or image of one) with a damaged first page: no table needed
            say("  that file system starts at the very beginning, so this is a partition on its own and needs no table.")
            parts = cands; cands = []
        if cands:
          say(f"  PROPOSED: a new {'GPT' if use_gpt else 'MBR'} table with these {len(cands)} partition(s).")
          how("a table is just a list of start and end positions; writing it back makes the file systems visible again without touching them.")
          plan.add(f"write a rebuilt {'GPT' if use_gpt else 'MBR'} partition table", build_gpt(nsec, cands) if use_gpt else build_mbr(s0, cands))
          plan.extra_backup = [("first-MB.bin", 0, min(MB, d.size)), ("last-MB.bin", max(0, d.size - MB), min(MB, d.size))]
          parts = cands
    for p in parts: p.setdefault("kind", None)
    say(""); say("[2/3] File systems")
    for p in parts: check_fs(d, p["start"], p["size"], p["kind"], plan, fix)
    if fix and getattr(plan, "copyfix", None):
        work = args.get("work") or (os.path.dirname(os.path.realpath(target)) if not target.startswith("/dev/") else os.path.join(STICK, "Logs", "disksurgeon"))
        os.makedirs(work, exist_ok=True)
        for item in plan.copyfix:
            if not copy_repair(d, plan, item, work, fix): plan.notes.append("(that repair couldn't be tested, so it will not be written)"); plan.writes = [w for w in plan.writes if not item[1] <= w[0] < item[1] + item[2]]
    d.close(); return plan, d

def main(argv):
    global LOGF
    args = dict(apply="--apply" in argv, deep="--deep" in argv); rest = [a for a in argv if a not in ("--apply", "--deep")]
    for k in ("--table", "--work", "--backup"):
        if k in rest: i = rest.index(k); args[k[2:]] = rest[i + 1]; del rest[i:i + 2]
    logdir = os.path.join(STICK, "Logs") if os.access(STICK, os.W_OK) else os.path.expanduser("~")
    os.makedirs(logdir, exist_ok=True); LOGF = os.path.join(logdir, "disksurgeon.log")
    if not rest:
        say("Disk surgeon rebuilds lost partition tables and damaged file-system records (ext, FAT, exFAT, NTFS).")
        say("Give it a disk, a partition or a disk image, e.g.  disksurgeon.py /dev/sdb   or   disksurgeon.py ~/broken-disk.img")
        say("Best practice: make an image first (disksurgeon.py image /dev/sdb disk.img) and repair the image."); return 1
    if rest[0] == "undo" and len(rest) > 1: return undo(rest[1])
    if rest[0] == "image" and len(rest) > 2:
        d = Disk(rest[1]); say(f"Copying {rest[1]} ({human(d.size)}) to {rest[2]}; unreadable spots become zeros.")
        how("a failing disk gets worse each time it's read, so it's read once, and every repair is tried on the copy.")
        if os.path.exists(rest[2]): raise Stop(f"{rest[2]} already exists. Pick a new file name, so nothing is overwritten.")
        if shutil.disk_usage(os.path.dirname(os.path.abspath(rest[2]))).free < d.size: raise Stop("Not enough free space there for the image.")
        sparse_copy(d, 0, d.size, rest[2]); d.close()
        if d.bad: say(f"WARNING: {human(d.bad)} couldn't be read and is zeros in the image. The rest was copied."); return 1
        say("Image done: every part of the disk was read."); return 0
    target = rest[0]
    if not os.path.exists(target): raise Stop(f"Couldn't find {target}.")
    if OS == "Windows" and target.startswith(("\\\\.\\", "\\\\?\\")): raise Stop("On Windows the disk surgeon works on image files only; start the computer from the stick's Linux to repair a disk.")
    args["part"] = bool(re.search(r"(\d+p\d+|[a-z]\d+|s\d+)$", target)) and target.startswith("/dev/")
    try: Disk(target).close()
    except PermissionError: raise Stop("Reading a whole disk needs admin rights. Run it with sudo (or from the Unbrick menu).")
    fix = MODE == "auto" or args["apply"]
    if args["apply"]: refuse_unsafe(target)
    seen = look(target) if args["apply"] else None
    plan, _ = survey(target, args, fix)
    say(""); say("[3/3] Repairs")
    if not plan.writes:
        say("Nothing to rewrite." if not plan.notes else "Nothing could be prepared safely; see above.")
        if plan.notes and not fix: [say("  would: " + n) for n in plan.notes]
        return 0 if not plan.notes else 1
    for n in plan.notes: say(("  " if n.startswith("  ") else "  - ") + n.strip())
    if not args["apply"]:
        say(""); say(f"Nothing has been written. To do it: sudo python3 {os.path.abspath(__file__)} --apply {target}" + ("" if fix else "  (run with MODE=auto or --apply to test it first)"))
        return 1
    refuse_unsafe(target)
    confirm("REBUILD", describe(target)); refuse_unsafe(target)
    if look(target) != seen: raise Stop(f"{target} is a different disk now, or it changed while you were deciding. Nothing was written; start again.")
    bdir = args.get("backup") or os.path.join(os.path.dirname(LOGF), "disksurgeon-undo", time.strftime("%Y%m%d-%H%M%S"))
    save_and_write(target, plan.writes, bdir, plan.extra_backup)
    say(f"  WRITTEN. The old bytes are saved in {bdir}; undo with: sudo python3 {os.path.abspath(__file__)} undo {bdir}")
    say(""); say("Checking the disk again after the repair...")
    plan2, _ = survey(target, dict(args, apply=False), False)
    if plan2.writes or any("DAMAGED" in n for n in plan2.notes): say("Something still needs work; see above."); return 1
    say(""); say("Repaired. Every structure the surgeon knows reads as healthy now."); return 0

if __name__ == "__main__":
    try: sys.exit(main(sys.argv[1:]))
    except Stop as e: say(str(e)); sys.exit(1)
    except KeyboardInterrupt: say("Stopped."); sys.exit(1)
    except Exception:
        log(traceback.format_exc()); say("The disk surgeon hit something unexpected and stopped. Nothing more was written; details are in the log."); sys.exit(2)
