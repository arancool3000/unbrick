"""MP4 / MOV videos.

Two kinds of damage:
1. No index ("moov" atom): the camera, GoPro or phone stopped recording suddenly (battery, crash, card full)
   and never wrote the index that says where each frame is. The pictures and sound are still in the file.
   Repair needs a GOOD video from the same camera with the same settings (--ref, or found automatically in the
   same folder). With untrunc on the stick (Tools/<OS>/untrunc) picture and sound are rebuilt. Without it, a
   standard-library rebuild recovers the picture (H.264/H.265) without sound.
2. Index present but the file was cut off (an unfinished copy or download): the index is trimmed to the
   frames that are really in the file.
"""
import os, re, struct

from bf_common import REST, Outcome, Plain, Fine, Data, copy_range, duration, find_tool, run, write_atomic

CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts", b"dinf", b"udta", b"mvex"}
VIDEO_EXT = (".mp4", ".mov", ".m4v", ".lrv", ".3gp", ".mts")
SOUND_EXT = (".m4a", ".m4b", ".m4r")


def top_boxes(mm, size):
    """[(type, start, header length, end, complete)] for the top level of the file."""
    out = []; i = 0
    while i + 8 <= size:
        ln = struct.unpack(">I", mm[i:i + 4])[0]; t = bytes(mm[i + 4:i + 8])
        hl = 8
        if not re.match(rb"^[A-Za-z0-9 \xa9_\-]{4}$", t):
            break
        if ln == 1:
            if i + 16 > size: break
            ln = struct.unpack(">Q", mm[i + 8:i + 16])[0]; hl = 16
        elif ln == 0:
            ln = size - i
        if ln < hl:
            break
        out.append((t, i, hl, min(i + ln, size), i + ln <= size))
        i += ln
    return out


def boxes(b):
    """Parse a box body into [(type, bytes of the whole box)]."""
    out = []; i = 0
    while i + 8 <= len(b):
        ln = struct.unpack(">I", b[i:i + 4])[0]; t = bytes(b[i + 4:i + 8]); hl = 8
        if ln == 1:
            ln = struct.unpack(">Q", b[i + 8:i + 16])[0]; hl = 16
        elif ln == 0:
            ln = len(b) - i
        if ln < 8 or i + ln > len(b):
            break
        out.append((t, bytes(b[i:i + ln])))
        i += ln
    return out


def body(box):
    ln = struct.unpack(">I", box[:4])[0]
    return box[16:] if ln == 1 else box[8:]


def mkbox(t, payload):
    if len(payload) + 8 > 0xFFFFFFFF:
        return struct.pack(">I", 1) + t + struct.pack(">Q", len(payload) + 16) + payload
    return struct.pack(">I", len(payload) + 8) + t + payload


def find(box_list, *path):
    cur = box_list
    hit = None
    for t in path:
        hit = next((b for tt, b in cur if tt == t), None)
        if hit is None:
            return None
        cur = boxes(body(hit))
    return hit


def handler(trak):
    h = find(boxes(body(trak)), b"mdia", b"hdlr")
    return body(h)[8:12] if h else None


# ---------------------------------------------------------------- sample tables

def _full(b):
    return b[0], b[4:]


MAX_SAMPLES = 10000000      # 46 hours of 60 fps video; every one costs memory (uncompressed sound can have more)


def sample_table(stbl):
    """(sizes, offsets) of every sample, from stsz/stz2, stsc and stco/co64."""
    try:
        return _sample_table(stbl)
    except (struct.error, KeyError, TypeError, IndexError, OverflowError):
        # counts that point past the end of their own table: the index is too damaged to trust
        raise Plain("its index is too badly damaged to use")


def last_byte(stbl):
    """Where the last sample of a track ends, worked out per chunk (uncompressed sound has millions of samples)."""
    try:
        kids = dict(boxes(body(stbl)))
        p = body(kids[b"stsz"]); const, n = struct.unpack(">II", p[4:12])
        sizes = None if const else struct.unpack(">%dI" % n, p[12:12 + 4 * n])
        w, t = (8, b"co64") if b"co64" in kids else (4, b"stco")
        q = body(kids[t]); nc = struct.unpack(">I", q[4:8])[0]
        chunks = struct.unpack(">%d%s" % (nc, "Q" if w == 8 else "I"), q[8:8 + w * nc])
        p = body(kids[b"stsc"]); m = struct.unpack(">I", p[4:8])[0]
        stsc = [struct.unpack(">II", p[8 + 12 * k:16 + 12 * k]) for k in range(m)]
    except (struct.error, KeyError, IndexError, OverflowError):
        raise Plain("its index is too badly damaged to use")
    s = 0; k = -1; end = 0
    for ci, off in enumerate(chunks):
        while k + 1 < len(stsc) and stsc[k + 1][0] - 1 <= ci:
            k += 1
        take = min(stsc[k][1] if k >= 0 else 0, n - s)
        if take <= 0:
            continue
        end = max(end, off + (const * take if const else sum(sizes[s:s + take]))); s += take
    return end


def _sample_table(stbl):
    kids = dict(boxes(body(stbl)))
    if b"stsz" in kids:
        p = body(kids[b"stsz"]); const, n = struct.unpack(">II", p[4:12])
        if n > MAX_SAMPLES:
            raise Plain("its sound is stored in more pieces than this repair can handle")
        sizes = [const] * n if const else list(struct.unpack(">%dI" % n, p[12:12 + 4 * n]))
    else:
        raise Plain("its index is of a rare kind this repair doesn't know")
    if b"co64" in kids:
        p = body(kids[b"co64"]); n = struct.unpack(">I", p[4:8])[0]
        chunks = list(struct.unpack(">%dQ" % n, p[8:8 + 8 * n]))
    else:
        p = body(kids[b"stco"]); n = struct.unpack(">I", p[4:8])[0]
        chunks = list(struct.unpack(">%dI" % n, p[8:8 + 4 * n]))
    p = body(kids[b"stsc"]); n = struct.unpack(">I", p[4:8])[0]
    stsc = [struct.unpack(">III", p[8 + 12 * k:20 + 12 * k]) for k in range(n)]
    offsets = []; s = 0; descs = []; at = 0; spc, di = 0, 1
    for ci in range(len(chunks)):
        while at < len(stsc) and stsc[at][0] - 1 <= ci:      # in order: a search per chunk took hours on long films
            _, spc, di = stsc[at]; at += 1
        off = chunks[ci]
        for _ in range(spc):
            if s >= len(sizes):
                break
            offsets.append(off); descs.append(di); off += sizes[s]; s += 1
    return sizes[:len(offsets)], offsets, descs


def _runs_truncate(entries, n):
    """Run-length table [(count, value)] cut to the first n samples."""
    out = []; left = n
    for c, v in entries:
        if left <= 0: break
        k = min(c, left); out.append((k, v)); left -= k
    return out


def new_stbl(stbl, sizes, offsets, keys=None, delta=None, n_keep=None, desc=1, ctts=None):
    """A sample table for exactly these samples (one sample per chunk, 64-bit offsets)."""
    kids = boxes(body(stbl))
    n = len(sizes)
    out = []
    for t, b in kids:
        p = body(b)
        if t == b"stsd":
            out.append(b)
        elif t == b"stts":
            if delta is not None:
                out.append(mkbox(t, b"\0\0\0\0" + struct.pack(">III", 1, n, delta)))
            else:
                m = struct.unpack(">I", p[4:8])[0]
                ent = [struct.unpack(">II", p[8 + 8 * k:16 + 8 * k]) for k in range(m)]
                ent = _runs_truncate(ent, n)
                out.append(mkbox(t, p[:4] + struct.pack(">I", len(ent)) + b"".join(struct.pack(">II", *e) for e in ent)))
        elif t == b"ctts":
            if delta is not None:
                continue           # composition offsets are unknown after a rebuild
            m = struct.unpack(">I", p[4:8])[0]
            ent = [struct.unpack(">II", p[8 + 8 * k:16 + 8 * k]) for k in range(m)]
            ent = _runs_truncate(ent, n)
            out.append(mkbox(t, p[:4] + struct.pack(">I", len(ent)) + b"".join(struct.pack(">II", *e) for e in ent)))
        elif t == b"stss":
            if keys is None:
                m = struct.unpack(">I", p[4:8])[0]
                keys = [k for k in struct.unpack(">%dI" % m, p[8:8 + 4 * m]) if k <= n]
            out.append(mkbox(t, b"\0\0\0\0" + struct.pack(">I", len(keys)) + b"".join(struct.pack(">I", k) for k in keys)))
        elif t in (b"stsz", b"stz2"):
            out.append(mkbox(b"stsz", b"\0\0\0\0" + struct.pack(">II", 0, n) + struct.pack(">%dI" % n, *sizes)))
        elif t == b"stsc":
            out.append(mkbox(t, b"\0\0\0\0" + struct.pack(">IIII", 1, 1, 1, desc)))
        elif t in (b"stco", b"co64"):
            out.append(mkbox(b"co64", b"\0\0\0\0" + struct.pack(">I", n) + struct.pack(">%dQ" % n, *offsets)))
        elif t in (b"sdtp", b"sgpd", b"sbgp", b"stps", b"subs", b"saiz", b"saio"):
            continue
        else:
            out.append(b)
    if ctts is not None and delta is not None:
        runs = []
        for c in ctts:
            if runs and runs[-1][1] == c * delta: runs[-1][0] += 1
            else: runs.append([1, c * delta])
        out.append(mkbox(b"ctts", b"\0\0\0\0" + struct.pack(">I", len(runs)) + b"".join(struct.pack(">II", a, b) for a, b in runs)))
    if keys is not None and not any(t == b"stss" for t, _ in kids):
        if len(keys) < n:
            out.append(mkbox(b"stss", b"\0\0\0\0" + struct.pack(">I", len(keys)) + b"".join(struct.pack(">I", k) for k in keys)))
    return mkbox(b"stbl", b"".join(out))


def _set_duration(box, t, dur, which):
    """Rewrite the duration field of an mvhd / tkhd / mdhd box."""
    p = bytearray(body(box)); v = p[0]
    if t == b"tkhd":
        pos = 4 + (8 + 8 + 4 + 4 if v == 1 else 4 + 4 + 4 + 4)
    else:
        pos = 4 + (8 + 8 + 4 if v == 1 else 4 + 4 + 4)
    if v == 1:
        p[pos:pos + 8] = struct.pack(">Q", dur)
    else:
        p[pos:pos + 4] = struct.pack(">I", min(dur, 0xFFFFFFFF))
    return mkbox(t, bytes(p))


def _timescale(box, t):
    p = body(box); v = p[0]
    pos = 4 + (8 + 8 if v == 1 else 4 + 4)
    return struct.unpack(">I", p[pos:pos + 4])[0]


def rebuild_trak(trak, stbl_new, n_samples_dur, mv_ts):
    """trak with a new stbl and durations; edit lists dropped (they refer to the old length)."""
    out = []
    mdhd = find(boxes(body(trak)), b"mdia", b"mdhd")
    ts = _timescale(mdhd, b"mdhd")
    for t, b in boxes(body(trak)):
        if t == b"edts":
            continue
        if t == b"tkhd":
            b = _set_duration(b, t, int(n_samples_dur * mv_ts / float(ts)), 0)
        elif t == b"mdia":
            kids = []
            for t2, b2 in boxes(body(b)):
                if t2 == b"mdhd":
                    b2 = _set_duration(b2, t2, n_samples_dur, 0)
                elif t2 == b"minf":
                    k3 = []
                    for t3, b3 in boxes(body(b2)):
                        k3.append(stbl_new if t3 == b"stbl" else b3)
                    b2 = mkbox(b"minf", b"".join(k3))
                kids.append(b2)
            b = mkbox(b"mdia", b"".join(kids))
        out.append(b)
    return mkbox(b"trak", b"".join(out))


def _track_dur(stbl, n):
    p = body(dict(boxes(body(stbl)))[b"stts"])
    m = struct.unpack(">I", p[4:8])[0]
    ent = _runs_truncate([struct.unpack(">II", p[8 + 8 * k:16 + 8 * k]) for k in range(m)], n)
    return sum(c * v for c, v in ent)


# ---------------------------------------------------------------- checks

def analyse(path):
    with Data(path) as d:
        tops = top_boxes(d.mm, d.size)
        types = [t[0] for t in tops]
        info = {"tops": tops, "size": d.size, "moov": None, "mdat": None}
        for t, s, hl, e, comp in tops:
            if t == b"moov" and comp:
                info["moov"] = bytes(d.mm[s:e])
            if t == b"mdat" and info["mdat"] is None:
                info["mdat"] = (s, hl, e, comp)
        if info["mdat"] is None:
            # some cameras leave an mdat whose size field is garbage; find it by name
            k = d.mm.find(b"mdat", 0, 1 << 20)
            if k >= 4:
                info["mdat"] = (k - 4, 8, d.size, False)
    return info


def is_sound(path):
    """A voice memo or song (.m4a) is stored just like a video, without the picture."""
    with open(path, "rb") as f:
        h = f.read(12)
    return h[4:8] == b"ftyp" and h[8:11] in (b"M4A", b"M4B") or os.path.splitext(path)[1].lower() in SOUND_EXT


CUT = "the end of it is missing (the copy, download or recording stopped early)"


def in_pieces(info):
    return any(t[0] == b"moof" for t in info["tops"])


def check(path):
    info = analyse(path)
    if info["moov"] is None:
        if info["mdat"] is not None:
            return ["its index is missing, because the recording or copy stopped before it was finished"]
        return ["there is no picture or sound data to be found in it"]
    if in_pieces(info) and info["tops"][-1][0] in (b"moof", b"mdat") and not info["tops"][-1][4]:
        return [CUT]           # screen recorders and streaming sites save a video as a row of short pieces
    try:
        for t, trak in boxes(body(info["moov"])):
            if t != b"trak":
                continue
            stbl = find(boxes(body(trak)), b"mdia", b"minf", b"stbl")
            if stbl is None:
                continue
            if b"stsz" not in dict(boxes(body(stbl))):
                continue
            if last_byte(stbl) > info["size"]:
                return [CUT]
    except (struct.error, KeyError, IndexError, Plain):
        return ["its index is damaged"]
    return []


def check_file(path):
    problems = check(path)
    if not problems:         # reading every picture of a film would take as long as watching it
        raise Fine("Only its length and index were checked, so play it to be sure.")
    return problems


# ---------------------------------------------------------------- finding a reference video

def _picture_track(moov):
    return next((b for t, b in boxes(body(moov)) if t == b"trak" and handler(b) == b"vide"), None)


def _has_timing(path):
    """Only a video whose index says how long each frame lasts can lend it (one saved in pieces doesn't)."""
    trak = _picture_track(analyse(path)["moov"])
    stts = trak and find(boxes(body(trak)), b"mdia", b"minf", b"stbl", b"stts")
    return bool(stts) and struct.unpack(">I", body(stts)[4:8])[0] > 0


def find_reference(path):
    folder = os.path.dirname(os.path.abspath(path))
    me = os.path.basename(path)
    ext = os.path.splitext(me)[1].lower()
    with open(path, "rb") as f:
        head = f.read(64)
    brand = head[8:12] if head[4:8] == b"ftyp" else None
    best = None
    try:
        names = os.listdir(folder)
    except OSError:
        return None
    for n in names:
        if n == me or "(repaired" in n or not n.lower().endswith(VIDEO_EXT):
            continue
        p = os.path.join(folder, n)
        try:
            if check(p) or not _has_timing(p):
                continue
            with open(p, "rb") as f:
                h = f.read(64)
        except Exception:
            continue
        score = 0
        if os.path.splitext(n)[1].lower() == ext: score += 2
        if brand and h[4:8] == b"ftyp" and h[8:12] == brand: score += 4
        prefix = re.sub(r"\d+$", "", os.path.splitext(n)[0])
        if prefix and prefix == re.sub(r"\d+$", "", os.path.splitext(me)[0]): score += 3
        size = os.path.getsize(p)
        if best is None or (score, size) > best[0]:
            best = ((score, size), p)
    return best[1] if best else None


# ---------------------------------------------------------------- repair: index present, file cut off

def trim(path, out, info):
    moov = info["moov"]; size = info["size"]
    mvhd = find(boxes(body(moov)), b"mvhd")
    mv_ts = _timescale(mvhd, b"mvhd")
    traks = []; others = []; gone = []; kept = whole = 0; best = -1
    for t, b in boxes(body(moov)):
        if t != b"trak":
            if t not in (b"mvhd",):
                others.append(b)
            continue
        stbl = find(boxes(body(b)), b"mdia", b"minf", b"stbl")
        sizes, offsets, descs = sample_table(stbl)
        n = 0
        while n < len(sizes) and offsets[n] + sizes[n] <= size:
            n += 1
        ts = float(_timescale(find(boxes(body(b)), b"mdia", b"mdhd"), b"mdhd")) or 1.0
        full = _track_dur(stbl, len(sizes)) / ts; rank = 2 if handler(b) == b"vide" else 1 if handler(b) == b"soun" else 0
        if rank > best or (rank == best and full > whole):       # the picture's length is what people see
            best, whole, kept = rank, full, _track_dur(stbl, n) / ts
        if n == 0:
            if sizes and rank:
                gone.append("picture" if rank == 2 else "sound")
            continue
        traks.append((b, stbl, sizes[:n], offsets[:n], descs[0] if descs else 1))
    if not traks:
        raise Plain("none of its picture or sound is in the file; only the index is")
    # layout: everything before and after the old moov stays; moov is rewritten in place of the old one
    tops = info["tops"]
    def build(delta):
        new_traks = []; durs = []
        for b, stbl, sz, off, desc in traks:
            st = new_stbl(stbl, sz, [o + delta(o) for o in off], desc=desc)
            mdhd = find(boxes(body(b)), b"mdia", b"mdhd")
            dur = _track_dur(stbl, len(sz))
            durs.append(dur * mv_ts / float(_timescale(mdhd, b"mdhd")))
            new_traks.append(rebuild_trak(b, st, dur, mv_ts))
        mv = _set_duration(mvhd, b"mvhd", int(max(durs)), 0)
        return mkbox(b"moov", mv + b"".join(new_traks) + b"".join(o for o in others if o[4:8] != b"udta" or True)), max(durs)
    mstart = next(s for t, s, hl, e, c in tops if t == b"moov")
    mend = next(e for t, s, hl, e, c in tops if t == b"moov")
    trial, _ = build(lambda o: 0)
    shift = len(trial) - (mend - mstart)
    newmoov, _ = build(lambda o: shift if o >= mend else 0)
    with Data(path) as d:
        def writer(f):
            for t, s, hl, e, comp in tops:
                if t == b"moov":
                    f.write(newmoov)
                elif t == b"mdat" and not comp:
                    # the size field says more than is there: fix it
                    real = e - s
                    if hl == 16:
                        f.write(struct.pack(">I", 1) + b"mdat" + struct.pack(">Q", real))
                    else:
                        f.write(struct.pack(">I", real if real <= 0xFFFFFFFF else 0) + b"mdat")
                    copy_range(d.f, f, s + hl, real - hl)
                else:
                    copy_range(d.f, f, s, e - s)
            last = tops[-1][3] if tops else 0
            if last < size:
                copy_range(d.f, f, last, size - last)
        write_atomic(out, writer)
    frac = min(1.0, kept / whole) if whole else None
    if whole - kept <= 0.1 and not gone:         # a last frame or two: nobody can see that
        return Outcome("repaired", "All %s of it plays again." % duration(whole), 1.0, [out])
    if gone:
        return Outcome("partial", "Saved what is in the file, but its %s is missing." % " and ".join(gone), frac, [out])
    return Outcome("partial", "Saved the first %s of %s. %s" % (duration(kept), duration(whole), REST), frac, [out])


def trim_pieces(path, out, info):
    """A video saved in pieces: keep every piece that is whole."""
    end = 0; first = True
    for t, s, hl, e, complete in info["tops"]:
        if not complete:
            break
        if t != b"moof":
            end = e; first = first and t != b"mdat"
    if first:
        raise Plain("none of its picture or sound is in the file")
    with Data(path) as d:
        write_atomic(out, lambda f: copy_range(d.f, f, 0, end))
    return Outcome("partial", "Saved everything up to where the file breaks off. " + REST, None, [out])


# ---------------------------------------------------------------- repair: no index (stdlib, picture only)

def _codec(trak):
    stsd = find(boxes(body(trak)), b"mdia", b"minf", b"stbl", b"stsd")
    if stsd is None:
        return None, 4
    p = body(stsd)
    entry = p[8:]
    fmt = entry[4:8]
    nls = 4
    if fmt in (b"avc1", b"avc3"):
        k = entry.find(b"avcC")
        if k > 0: nls = (entry[k + 8] & 3) + 1
        return "h264", nls
    if fmt in (b"hvc1", b"hev1"):
        k = entry.find(b"hvcC")
        if k > 0: nls = (entry[k + 4 + 21] & 3) + 1
        return "h265", nls
    return None, 4


def _nal_ok(mm, p, end, codec, nls):
    if p + nls + 2 > end:
        return None
    ln = int.from_bytes(mm[p:p + nls], "big")
    if ln < 2 or p + nls + ln > end or ln > 64 << 20:
        return None
    h = mm[p + nls]
    if h & 0x80:
        return None
    if codec == "h264":
        t = h & 0x1F
        if t not in (1, 5, 6, 7, 8, 9, 12):
            return None
        if t in (5, 7, 8) and not (h & 0x60):
            return None      # these always have a non-zero reference level
        return ln, t, (mm[p + nls + 1] & 0x80) != 0
    t = (h >> 1) & 0x3F
    if t > 40 or (22 <= t <= 31):
        return None
    if (mm[p + nls + 1] & 7) == 0:
        return None          # temporal id + 1 is never 0
    return ln, t, (t < 32 and ln > 2 and (mm[p + nls + 2] & 0x80) != 0)


# ---------------------------------------------------------------- frame order (H.264 B-frames)

class _Bits(object):
    def __init__(self, b):
        # drop emulation-prevention bytes (00 00 03)
        out = bytearray(); z = 0
        for c in b:
            if z >= 2 and c == 3:
                z = 0; continue
            out.append(c); z = z + 1 if c == 0 else 0
        self.v = int.from_bytes(bytes(out), "big"); self.n = len(out) * 8; self.p = 0

    def u(self, k):
        if self.p + k > self.n:
            raise ValueError
        x = (self.v >> (self.n - self.p - k)) & ((1 << k) - 1); self.p += k
        return x

    def ue(self):
        z = 0
        while not self.u(1):
            z += 1
            if z > 31: raise ValueError
        return (1 << z) - 1 + (self.u(z) if z else 0)

    def se(self):
        k = self.ue()
        return (k + 1) // 2 if k & 1 else -(k // 2)


def _sps(avcc):
    """What the slice headers need from the H.264 sequence header (stored in the reference's avcC)."""
    n_sps = avcc[5] & 31
    if not n_sps:
        return None
    ln = struct.unpack(">H", avcc[6:8])[0]
    b = _Bits(avcc[9:8 + ln])         # skip the NAL header byte
    prof = b.u(8); b.u(8); b.u(8); b.ue()
    sep = 0
    if prof in (100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134, 135):
        cf = b.ue()
        if cf == 3: sep = b.u(1)
        b.ue(); b.ue(); b.u(1)
        if b.u(1):
            for i in range(8 if cf != 3 else 12):
                if b.u(1):
                    last = nxt = 8
                    for _ in range(16 if i < 6 else 64):
                        if nxt:
                            nxt = (last + b.se() + 256) % 256
                        last = nxt or last
    fn_bits = b.ue() + 4
    poc_type = b.ue()
    if poc_type != 0:
        return None
    poc_bits = b.ue() + 4
    b.ue(); b.u(1); b.ue(); b.ue()
    frame_mbs_only = b.u(1)
    return {"sep": sep, "fn": fn_bits, "poc": poc_bits, "fmo": frame_mbs_only}


def h264_order(mm, samples, nls, sps):
    """Composition offsets (in frames) for each sample, from picture order counts. None if not possible."""
    if not sps:
        return None
    pocs = []; idr_flags = []
    prev_msb = prev_lsb = 0; maxl = 1 << sps["poc"]
    for off, size, key in samples:
        p = off; end = off + size; got = None
        while p + nls < end:
            ln = int.from_bytes(mm[p:p + nls], "big"); h = mm[p + nls]; t = h & 31
            if t in (1, 5):
                try:
                    b = _Bits(mm[p + nls + 1:p + nls + 1 + min(ln - 1, 40)])
                    b.ue(); b.ue(); b.ue()
                    if sps["sep"]: b.u(2)
                    b.u(sps["fn"])
                    if not sps["fmo"] and b.u(1): b.u(1)
                    if t == 5: b.ue()
                    lsb = b.u(sps["poc"])
                except ValueError:
                    return None
                got = (lsb, t == 5, (h >> 5) & 3)
                break
            p += nls + ln
        if got is None:
            return None
        lsb, idr, ref = got
        if idr:
            prev_msb = prev_lsb = 0
        if lsb < prev_lsb and prev_lsb - lsb >= maxl // 2: msb = prev_msb + maxl
        elif lsb > prev_lsb and lsb - prev_lsb > maxl // 2: msb = prev_msb - maxl
        else: msb = prev_msb
        pocs.append(msb + lsb); idr_flags.append(idr)
        if ref:
            prev_msb, prev_lsb = msb, lsb
    # display order: pictures sorted by POC inside each IDR-to-IDR stretch
    disp = [0] * len(pocs); start = 0
    for i in range(1, len(pocs) + 1):
        if i == len(pocs) or idr_flags[i]:
            seg = sorted(range(start, i), key=lambda k: (pocs[k], k))
            for rank, k in enumerate(seg):
                disp[k] = start + rank
            start = i
    if disp == list(range(len(disp))):
        return None                    # no B-frames: nothing to do
    delay = max(i - d for i, d in enumerate(disp))
    return [d - i + delay for i, d in enumerate(disp)]


def _h264_slice_ok(mm, q):
    """The first fields of an H.264 slice header: first macroblock 0, a valid slice type, a small PPS id."""
    bits = int.from_bytes(mm[q + 1:q + 7], "big"); n = 48; pos = 0
    def ue():
        nonlocal pos
        z = 0
        while pos < n and not (bits >> (n - 1 - pos)) & 1:
            z += 1; pos += 1
            if z > 8:
                return None
        pos += 1
        v = 0
        for _ in range(z):
            v = (v << 1) | ((bits >> (n - 1 - pos)) & 1); pos += 1
        return (1 << z) - 1 + v
    first = ue(); st = ue(); pps = ue()
    return first == 0 and st is not None and st <= 9 and pps is not None and pps <= 7


def walk_nals(mm, start, end, codec, nls, deadline=None):
    """Samples [(offset, size, keyframe)] found by walking length-prefixed NAL units. Data that isn't
    video (the sound) is stepped over."""
    import time
    samples = []; cur = None; p = start; skipped = 0
    vcl = (lambda t: 1 <= t <= 5) if codec == "h264" else (lambda t: t < 32)
    key = (lambda t: t == 5) if codec == "h264" else (lambda t: 16 <= t <= 21)
    starts_au = (lambda t: t in (6, 7, 8, 9)) if codec == "h264" else (lambda t: t in (32, 33, 34, 35, 39))
    last_vcl = False
    big = [0]
    def chain(q, k=2):
        """From q: a NAL unit that starts a new picture (and looks like one inside), followed by another
        NAL unit unless it is a slice (cameras and phones interleave single frames with sound)."""
        r0 = _nal_ok(mm, q, end, codec, nls)
        if r0 is None or not (starts_au(r0[1]) or (vcl(r0[1]) and r0[2])):
            return None
        if big[0] and r0[0] > 4 * big[0]:
            return None          # far bigger than any frame so far: a false match inside the sound data
        if vcl(r0[1]):
            return r0 if (codec != "h264" or _h264_slice_ok(mm, q + nls)) else None
        x = q
        for _ in range(k):
            if x >= end:
                return r0
            r = _nal_ok(mm, x, end, codec, nls)
            if r is None:
                return None
            x += nls + r[0]
        return r0
    while p < end:
        r = _nal_ok(mm, p, end, codec, nls)
        if r is None:
            if cur: samples.append(tuple(cur)); cur = None
            last_vcl = False
            # not video (usually the sound): jump to where the next run of video NAL units starts
            q = p + 1
            while q < end:
                q2 = mm.find(b"\x00", q, end)
                if q2 < 0:
                    q = end; break
                if chain(q2) is not None:
                    q = q2; break
                q = q2 + 1
                if deadline and (q2 & 4095) == 0 and time.time() > deadline:
                    q = end; break
            skipped += q - p; p = q
            if deadline and time.time() > deadline:
                break
            continue
        ln, t, first = r
        new_au = cur is None or (starts_au(t) and last_vcl) or (vcl(t) and first and cur is not None and cur[3])
        if new_au and cur:
            samples.append(tuple(cur)); cur = None
        if cur is None:
            cur = [p, 0, False, False]
        cur[1] = p + nls + ln - cur[0]
        if key(t): cur[2] = True
        if vcl(t):
            cur[3] = True
            if ln > big[0]: big[0] = ln
        last_vcl = vcl(t)
        p += nls + ln
    if cur: samples.append(tuple(cur))
    return [(o, s, k) for o, s, k, has_vcl in samples if has_vcl], skipped


def rebuild_no_index(path, ref, out, info):
    with Data(ref) as r:
        rinfo_tops = top_boxes(r.mm, r.size)
        rmoov = next((bytes(r.mm[s:e]) for t, s, hl, e, c in rinfo_tops if t == b"moov" and c), None)
        rftyp = next((bytes(r.mm[s:e]) for t, s, hl, e, c in rinfo_tops if t == b"ftyp"), None)
    if rmoov is None:
        raise Plain("the good video given has no index itself, so it can't be used")
    traks = [b for t, b in boxes(body(rmoov)) if t == b"trak"]
    vtrak = next((b for b in traks if handler(b) == b"vide"), None)
    if vtrak is None:
        raise Plain("the good video given has no picture")
    codec, nls = _codec(vtrak)
    if codec is None:
        raise Plain("this kind of video can only be rebuilt with the free program untrunc")
    stbl = find(boxes(body(vtrak)), b"mdia", b"minf", b"stbl")
    stts = body(dict(boxes(body(stbl)))[b"stts"])
    if not struct.unpack(">I", stts[4:8])[0]:
        raise Plain("the good video was saved in pieces, so its timing can't be used; pick one straight from the camera")
    delta = struct.unpack(">I", stts[12:16])[0]
    ms, mhl, me, _ = info["mdat"]
    import time
    with Data(path) as d:
        samples, skipped = walk_nals(d.mm, ms + mhl, info["size"], codec, nls, deadline=time.time() + 1800)
        if len(samples) < 2:
            raise Plain("the good video next to it doesn't match. Use one from the same camera with the same settings")
        ftyp = next((bytes(d.mm[s:e]) for t, s, hl, e, c in info["tops"] if t == b"ftyp"), None) or rftyp or b""
        data_start = ms + mhl
        data_len = info["size"] - data_start
        new_data_start = len(ftyp) + 16
        shift = new_data_start - data_start
        keys = [i + 1 for i, (_, _, k) in enumerate(samples) if k] or [1]
        order = None
        if codec == "h264":
            stsd = find(boxes(body(vtrak)), b"mdia", b"minf", b"stbl", b"stsd")
            k = body(stsd).find(b"avcC")
            try:
                order = h264_order(d.mm, samples, nls, _sps(body(stsd)[k + 4:]) if k > 0 else None)
            except (ValueError, IndexError, struct.error):
                order = None
        st = new_stbl(stbl, [s for _, s, _ in samples], [o + shift for o, _, _ in samples], keys=keys, delta=delta,
                      ctts=order)
        mvhd = find(boxes(body(rmoov)), b"mvhd")
        mv_ts = _timescale(mvhd, b"mvhd")
        mdhd = find(boxes(body(vtrak)), b"mdia", b"mdhd")
        ts = _timescale(mdhd, b"mdhd")
        dur = len(samples) * delta
        newtrak = rebuild_trak(vtrak, st, dur, mv_ts)
        moov = mkbox(b"moov", _set_duration(mvhd, b"mvhd", int(dur * mv_ts / float(ts)), 0) + newtrak)
        def writer(f):
            f.write(ftyp)
            f.write(struct.pack(">I", 1) + b"mdat" + struct.pack(">Q", data_len + 16))
            copy_range(d.f, f, data_start, data_len)
            f.write(moov)
        write_atomic(out, writer)
    secs = dur / float(ts)
    notes = ["the sound can be brought back too with the free program untrunc: see Repair broken files in the guide"]
    if codec == "h265":
        notes.append("it may play jerkily; untrunc fixes that as well")
    return Outcome("partial", "Rebuilt the picture, %s of it, but without the sound." % duration(secs), None, [out], notes)


def _used(out, data_len):
    """How much of the recording's data the rebuilt index points at: untrunc stops where it gets lost, without saying."""
    n = 0
    for t, b in boxes(body(analyse(out)["moov"])):
        if t == b"trak":
            p = body(find(boxes(body(b)), b"mdia", b"minf", b"stbl", b"stsz")); const, k = struct.unpack(">II", p[4:12])
            n += const * k if const else sum(struct.unpack(">%dI" % k, p[12:12 + 4 * k]))
    return min(1.0, n / float(max(1, data_len)))


def _untrunc(tool, ref, path, out):
    for extra in ([], ["-s"]):
        rc, so, se = run([tool, "-n"] + extra + ["-dst", out, ref, path], timeout=7200)
        if rc == 0 and os.path.exists(out) and os.path.getsize(out) > 1024 and not check(out):
            return True, bool(extra)
        if os.path.exists(out):
            os.remove(out)        # our own failed output
    return False, False


def repair(path, name_for, ref=None, note=None):
    ext = os.path.splitext(path)[1].lower()
    out = name_for(ext if ext in VIDEO_EXT + SOUND_EXT else ".mp4")
    info = analyse(path)
    if info["moov"] is not None:
        return (trim_pieces if in_pieces(info) else trim)(path, out, info)
    if info["mdat"] is None:
        raise Plain("there is no picture or sound data in the file")
    tool = find_tool(["untrunc"])
    if is_sound(path) and not (tool and ref):
        raise Plain("its index is written at the very end, and this file stops before that. Copy or download the "
                    "recording again if you can")
    ref = ref or find_reference(path)
    if not ref:
        raise Plain("its index was never written. Copy a good video from the same camera, with the same settings, into "
                    "the same folder and try again: the index can be worked out from that")
    if tool:
        ok, stepped = _untrunc(tool, ref, path, out)
        if ok:
            secs = None
            try:
                m = analyse(out)["moov"]
                mvhd = find(boxes(body(m)), b"mvhd"); p = body(mvhd)
                if p[0] == 1:
                    ts, dur = struct.unpack(">IQ", p[20:32])
                else:
                    ts, dur = struct.unpack(">II", p[12:20])
                secs = dur / float(ts) if ts else None
            except Exception:
                pass
            ms, mhl, me, _ = info["mdat"]
            try:
                used = _used(out, info["size"] - ms - mhl)
            except (struct.error, TypeError):
                used = 0.0
            what = "%spicture and sound" % (duration(secs) + " of " if secs else "")
            notes = ["worked out from %s" % os.path.basename(ref)]
            if stepped or used < 0.9:
                return Outcome("partial", "Rebuilt %s. Some of the recording could not be read, so parts may be missing."
                               % what, used, [out], notes)
            return Outcome("repaired", "Rebuilt %s." % what, 1.0, [out], notes)
    o = rebuild_no_index(path, ref, out, info)
    o.notes.append("worked out from %s" % os.path.basename(ref))
    return o
