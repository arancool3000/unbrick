#!/usr/bin/env python3
"""Read-only reader for FAT12/16/32 and exFAT memory cards, straight from the card (or an image of it).

Used by gadgets.py to:
  - recognise a gadget by its card layout even when the computer cannot open the card;
  - list exactly which parts of the card a file system repair can change (boot area, FATs, folders),
    so they are backed up first and can be put back with one undo command;
  - set the FAT "archive" flag on one folder entry (Nintendo Switch fix) when the computer's own
    tools cannot, with the changed sector backed up first by the caller.
Standard library only. Never writes unless set_attr() is called by the caller.
"""
import os, struct

ATTR_RO, ATTR_HIDDEN, ATTR_SYS, ATTR_VOL, ATTR_DIR, ATTR_ARCHIVE = 0x01, 0x02, 0x04, 0x08, 0x10, 0x20
MAX_DIRS = 200000


class FsError(Exception):
    """Plain-English reason the card could not be read."""


class Raw:
    """A disk, partition or image opened for sector-aligned access (Mac raw disks and Windows volumes need it)."""
    ALIGN = 4096

    def __init__(self, path, write=False):
        self.path = path
        try:
            self.f = open(path, "r+b" if write else "rb", buffering=0)
        except PermissionError:
            raise FsError("the card can't be written to: slide its lock switch to unlocked, or run Unbrick as administrator"
                          if write else "the card can only be read with administrator rights")
        except OSError as e:
            if write and e.errno == 30:      # EROFS: the card (or its reader) is write-protected
                raise FsError("the card is write-protected: slide its lock switch to unlocked and try again")
            raise FsError("the card could not be opened (is it still plugged in?)")

    def read(self, off, n):
        a = self.ALIGN
        start = off - off % a
        end = off + n
        end = end + (-end) % a
        try:
            self.f.seek(start)
            buf = b""
            while len(buf) < end - start:
                chunk = self.f.read(end - start - len(buf))
                if not chunk: break
                buf += chunk
        except OSError:
            raise FsError("the card gave a read error (it may be failing)")
        return buf[off - start: off - start + n]

    def write(self, off, data):
        a = self.ALIGN
        start = off - off % a
        end = off + len(data)
        end = end + (-end) % a
        buf = bytearray(self.read(start, end - start))
        if len(buf) < end - start:
            raise FsError("the write would go past the end of the card")
        buf[off - start: off - start + len(data)] = data
        try:
            self.f.seek(start); self.f.write(bytes(buf)); self.f.flush()
            try: os.fsync(self.f.fileno())
            except OSError: pass
        except OSError:
            raise FsError("the card refused the write (it may be locked or failing)")

    def close(self):
        try: self.f.close()
        except OSError: pass


def u16(b, o): return struct.unpack_from("<H", b, o)[0]
def u32(b, o): return struct.unpack_from("<I", b, o)[0]
def u64(b, o): return struct.unpack_from("<Q", b, o)[0]


class Entry:
    __slots__ = ("name", "is_dir", "attr", "cluster", "size", "loc", "nofat", "set_len")

    def __init__(self, name, is_dir, attr, cluster, size, loc, nofat=False, set_len=1):
        self.name, self.is_dir, self.attr, self.cluster, self.size = name, is_dir, attr, cluster, size
        self.loc, self.nofat, self.set_len = loc, nofat, set_len     # loc: byte offset of the (first) entry

    def __repr__(self): return f"Entry({self.name!r}, dir={self.is_dir}, attr=0x{self.attr:02x})"


class Volume:
    """kind: FAT12, FAT16, FAT32 or exFAT. offset: where the file system starts inside `raw` (0 for a partition)."""

    def __init__(self, raw, offset=0):
        self.raw, self.off = raw, offset
        bs = raw.read(offset, 512)
        if len(bs) < 512: raise FsError("the card is empty or unreadable")
        self.bs = bs
        if bs[3:11] == b"EXFAT   ":
            self._exfat(bs)
        elif bs[510:512] == b"\x55\xaa" and u16(bs, 11) in (512, 1024, 2048, 4096) and bs[13] in (1, 2, 4, 8, 16, 32, 64, 128):
            self._fat(bs)
        else:
            raise FsError("this is not a FAT32 or exFAT card (or its start is damaged)")
        self._fatcache = {}

    # ----- layout
    def _fat(self, bs):
        self.bps, self.spc = u16(bs, 11), bs[13]
        self.csize = self.bps * self.spc
        rsvd, nfats, rootent = u16(bs, 14), bs[16], u16(bs, 17)
        tot = u16(bs, 19) or u32(bs, 32)
        fatsz = u16(bs, 22) or u32(bs, 36)
        if not (rsvd and nfats and fatsz and tot): raise FsError("the card's start (boot sector) is damaged")
        rootsecs = (rootent * 32 + self.bps - 1) // self.bps
        self.fat_off = rsvd * self.bps
        self.fat_len = fatsz * self.bps
        self.nfats = nfats
        self.data_off = (rsvd + nfats * fatsz + rootsecs) * self.bps
        self.root_off, self.root_len = (rsvd + nfats * fatsz) * self.bps, rootsecs * self.bps
        self.clusters = (tot - (self.data_off // self.bps)) // self.spc
        self.kind = "FAT12" if self.clusters < 4085 else "FAT16" if self.clusters < 65525 else "FAT32"
        if u16(bs, 22) == 0 and rootent == 0: self.kind = "FAT32"    # FAT32 layout, whatever the cluster count
        self.size = tot * self.bps
        if self.kind == "FAT32":
            self.root_cluster = u32(bs, 44)
            self.serial = u32(bs, 67); self.label = bs[71:82].decode("latin-1").strip()
        else:
            self.root_cluster = 0
            self.serial = u32(bs, 39); self.label = bs[43:54].decode("latin-1").strip()
        self.eoc = {"FAT12": 0xFF8, "FAT16": 0xFFF8, "FAT32": 0x0FFFFFF8}[self.kind]

    def _exfat(self, bs):
        self.kind = "exFAT"
        self.bps = 1 << bs[108]; self.spc = 1 << bs[109]
        self.csize = self.bps * self.spc
        self.fat_off = u32(bs, 80) * self.bps
        self.fat_len = u32(bs, 84) * self.bps
        self.nfats = bs[110] or 1
        self.data_off = u32(bs, 88) * self.bps
        self.clusters = u32(bs, 92)
        self.root_cluster = u32(bs, 96)
        self.serial = u32(bs, 100)
        self.size = u64(bs, 72) * self.bps
        self.label = ""
        self.eoc = 0xFFFFFFF7
        if not (self.fat_off and self.data_off and self.root_cluster >= 2):
            raise FsError("the card's start (boot sector) is damaged")

    def cluster_off(self, c): return self.off + self.data_off + (c - 2) * self.csize

    def next_cluster(self, c):
        if self.kind == "FAT12":
            o = c + c // 2
            b = self._fatbytes(o, 2)
            v = u16(b, 0)
            return (v >> 4) if c & 1 else (v & 0xFFF)
        w = 2 if self.kind == "FAT16" else 4
        v = u16(self._fatbytes(c * 2, 2), 0) if w == 2 else u32(self._fatbytes(c * 4, 4), 0)
        return v & 0x0FFFFFFF if self.kind == "FAT32" else v

    def _fatbytes(self, o, n):
        page = o // 65536
        if page not in self._fatcache:
            if len(self._fatcache) > 512: self._fatcache.clear()
            self._fatcache[page] = self.raw.read(self.off + self.fat_off + page * 65536, 65536 + 8)
        b = self._fatcache[page]
        return b[o - page * 65536: o - page * 65536 + n]

    def chain(self, c, nofat=False, length=0):
        """Clusters of a file or folder, in order. Stops on loops and nonsense instead of failing."""
        if c < 2 or c >= self.clusters + 2: return []
        if nofat:
            n = max(1, (length + self.csize - 1) // self.csize)
            return list(range(c, min(c + n, self.clusters + 2)))
        out, seen = [], set()
        while 2 <= c < self.clusters + 2 and c not in seen and len(out) < 4_000_000:
            seen.add(c); out.append(c)
            c = self.next_cluster(c)
            if c >= self.eoc: break
        return out

    # ----- folders
    def _dir_extents(self, ent):
        """(offset, length) pieces holding a folder's entries."""
        if ent is None:   # the root folder
            if self.kind in ("FAT12", "FAT16"): return [(self.off + self.root_off, self.root_len)]
            return [(self.cluster_off(c), self.csize) for c in self.chain(self.root_cluster)]
        return [(self.cluster_off(c), self.csize) for c in self.chain(ent.cluster, ent.nofat, ent.size)]

    def listdir(self, ent=None):
        ext = self._dir_extents(ent)
        return self._ex_list(ext) if self.kind == "exFAT" else self._fat_list(ext)

    def _fat_list(self, ext):
        out, lfn = [], {}
        for off, ln in ext:
            b = self.raw.read(off, ln)
            for i in range(0, len(b) - 31, 32):
                e = b[i:i + 32]
                if e[0] == 0: return out
                if e[0] == 0xE5: lfn = {}; continue
                attr = e[11]
                if attr & 0x3F == 0x0F:
                    seq = e[0] & 0x1F
                    part = e[1:11] + e[14:26] + e[28:32]
                    lfn[seq] = part.decode("utf-16-le", "replace").split("\x00")[0].replace("￿", "")
                    continue
                if attr & ATTR_VOL: lfn = {}; continue
                if lfn:
                    name = "".join(lfn[k] for k in sorted(lfn))
                else:
                    base, ext3 = e[0:8].decode("latin-1").rstrip(), e[8:11].decode("latin-1").rstrip()
                    if e[12] & 0x08: base = base.lower()
                    if e[12] & 0x10: ext3 = ext3.lower()
                    name = base + ("." + ext3 if ext3 else "")
                    if name.startswith("\x05"): name = "\xe5" + name[1:]
                lfn = {}
                if name in (".", ".."): continue
                cl = (u16(e, 20) << 16 | u16(e, 26)) if self.kind == "FAT32" else u16(e, 26)
                out.append(Entry(name, bool(attr & ATTR_DIR), attr, cl, u32(e, 28), off + i))
        return out

    def _ex_list(self, ext):
        # gather the folder's bytes with their absolute positions (entry sets may cross clusters)
        out, ents = [], []
        for off, ln in ext:
            b = self.raw.read(off, ln)
            for i in range(0, len(b) - 31, 32):
                ents.append((off + i, b[i:i + 32]))
        i = 0
        while i < len(ents):
            loc, e = ents[i]
            t = e[0]
            if t == 0: break
            if t == 0x85:
                sec = e[1]
                group = ents[i:i + 1 + sec]
                if len(group) < 2 or group[1][1][0] != 0xC0: i += 1; continue
                attr = u16(e, 4)
                st = group[1][1]
                nofat = bool(st[1] & 0x02)
                nlen = st[3]
                name = "".join(g[1][2:32].decode("utf-16-le", "replace") for g in group[2:] if g[1][0] == 0xC1)[:nlen]
                out.append(Entry(name, bool(attr & ATTR_DIR), attr, u32(st, 20), u64(st, 24), loc, nofat, 1 + sec))
                i += 1 + sec; continue
            i += 1
        return out

    def find(self, path):
        """Entry for 'Nintendo/Contents' (case-insensitive), or None."""
        ent = None
        for part in [p for p in path.replace("\\", "/").split("/") if p]:
            hit = [e for e in self.listdir(ent) if e.name.lower() == part.lower()]
            if not hit: return None
            ent = hit[0]
        return ent

    def walk(self, top=None, maxdirs=MAX_DIRS):
        """Yield (path, folder_entry_or_None, children) for every folder, depth-first, loop-safe."""
        stack, seen, n = [("", top)], set(), 0
        while stack and n < maxdirs:
            path, ent = stack.pop()
            key = ent.cluster if ent else -1
            if key in seen: continue
            seen.add(key); n += 1
            try: kids = self.listdir(ent)
            except FsError: continue
            yield path, ent, kids
            for k in kids:
                if k.is_dir and k.cluster >= 2: stack.append((path + "/" + k.name if path else k.name, k))

    # ----- what a repair can change
    def metadata_extents(self, maxdirs=MAX_DIRS):
        """Every byte range a FAT/exFAT repair tool may rewrite: boot area and FATs, plus every folder
        (and, on exFAT, the allocation bitmap and up-case table). Coalesced and sorted."""
        ext = [(self.off, self.data_off)]          # boot sectors, FSInfo, both FATs (and FAT12/16 root)
        if self.kind == "exFAT":
            for e in self._ex_special():
                ext += [(self.cluster_off(c), self.csize) for c in self.chain(e[0], False, e[1])]
        for path, ent, kids in self.walk(maxdirs=maxdirs):
            ext += self._dir_extents(ent)
        return coalesce(ext)

    def _ex_special(self):
        out = []
        for off, ln in self._dir_extents(None):
            b = self.raw.read(off, ln)
            for i in range(0, len(b) - 31, 32):
                if b[i] in (0x81, 0x82): out.append((u32(b, i + 20), u64(b, i + 24)))
                if b[i] == 0: return out
        return out

    # ----- attribute change (caller backs up the sector first)
    def attr_patch(self, ent, new_attr):
        """(offset, new_bytes) that would set `ent`'s attributes. On exFAT the entry set's checksum is redone."""
        if self.kind != "exFAT":
            return ent.loc + 11, bytes([new_attr & 0xFF])
        n = ent.set_len * 32
        buf = bytearray(self._read_set(ent.loc, n))
        struct.pack_into("<H", buf, 4, new_attr)
        struct.pack_into("<H", buf, 2, ex_checksum(buf))
        return ent.loc, bytes(buf)

    def _read_set(self, loc, n):
        """An exFAT entry set's bytes; sets can continue in the folder's next cluster, so read entry by entry."""
        return self.raw.read(loc, n) if (loc - self.off - self.data_off) % self.csize + n <= self.csize else self._read_split(loc, n)

    def _read_split(self, loc, n):
        raise FsError("this folder entry crosses a cluster boundary; use the computer's own tools for it")


def ex_checksum(buf):
    c = 0
    for i, x in enumerate(buf):
        if i in (2, 3): continue
        c = (((c << 15) | (c >> 1)) & 0xFFFF) + x & 0xFFFF
    return c


def coalesce(ext):
    ext = sorted((o, l) for o, l in ext if l > 0)
    out = []
    for o, l in ext:
        if out and o <= out[-1][0] + out[-1][1]:
            po, pl = out[-1]; out[-1] = (po, max(pl, o + l - po))
        else:
            out.append((o, l))
    return out


def partitions(raw):
    """Start offsets of FAT/exFAT file systems on a whole card or image (MBR or GPT), or [0] if it is a bare volume."""
    b = raw.read(0, 512)
    if len(b) < 512: return []
    if b[3:11] == b"EXFAT   " or (b[0] in (0xEB, 0xE9) and u16(b, 11) in (512, 1024, 2048, 4096) and b[13] and u16(b, 14)):
        return [0]
    out = []
    if b[510:512] == b"\x55\xaa":
        for i in range(4):
            p = b[446 + 16 * i: 462 + 16 * i]
            typ, lba = p[4], u32(p, 8)
            if typ == 0xEE:      # GPT
                h = raw.read(512, 512)
                if h[0:8] == b"EFI PART":
                    tlba, cnt, esz = u64(h, 72), u32(h, 80), u32(h, 84)
                    tab = raw.read(tlba * 512, min(cnt, 128) * esz)
                    for j in range(min(cnt, 128)):
                        e = tab[j * esz:(j + 1) * esz]
                        if len(e) >= 48 and e[0:16] != b"\0" * 16: out.append(u64(e, 32) * 512)
                break
            if typ and lba: out.append(lba * 512)
    return out
