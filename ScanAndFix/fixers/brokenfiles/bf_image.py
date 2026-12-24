"""JPEG and PNG repair (standard library only).

JPEG: a photo that was cut off (the camera or the copy stopped) is closed properly so the visible part
opens; a damaged header is rebuilt from the file's own surviving tables, from a good photo taken by the
same camera (--ref, or found automatically in the same folder), or from the JPEG standard's tables.
The picture data is decoded (baseline JPEG) to measure how much of the photo is really there.

PNG: wrong checksums are recomputed, a broken signature is fixed, chunks are re-synchronised after
damage, and the picture data is unpacked as far as it goes; the complete rows are kept.
"""
import os, re, struct, time, zlib

from bf_common import Outcome, Plain, read_all, write_atomic, pct, inflate_salvage

# ================================================================ JPEG

SOF_MARKERS = set([0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF])
ZZ = [0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5, 12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13, 6, 7, 14,
      21, 28, 35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51, 58, 59, 52, 45, 38, 31, 39, 46, 53, 60,
      61, 54, 47, 55, 62, 63]
Q_LUM = [16, 11, 10, 16, 24, 40, 51, 61, 12, 12, 14, 19, 26, 58, 60, 55, 14, 13, 16, 24, 40, 57, 69, 56, 14, 17, 22,
         29, 51, 87, 80, 62, 18, 22, 37, 56, 68, 109, 103, 77, 24, 35, 55, 64, 81, 104, 113, 92, 49, 64, 78, 87, 103,
         121, 120, 101, 72, 92, 95, 98, 112, 100, 103, 99]
Q_CHR = [17, 18, 24, 47, 99, 99, 99, 99, 18, 21, 26, 66, 99, 99, 99, 99, 24, 26, 56, 99, 99, 99, 99, 99, 47, 66, 99,
         99, 99, 99, 99, 99] + [99] * 32


def _rng(a, b):
    return list(range(a, b + 1))


DC_LUM = ([0, 1, 5, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0], list(range(12)))
DC_CHR = ([0, 3, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0], list(range(12)))
AC_LUM = ([0, 2, 1, 3, 3, 2, 4, 3, 5, 5, 4, 4, 0, 0, 1, 0x7d],
          [0x01, 0x02, 0x03, 0x00, 0x04, 0x11, 0x05, 0x12, 0x21, 0x31, 0x41, 0x06, 0x13, 0x51, 0x61, 0x07, 0x22, 0x71,
           0x14, 0x32, 0x81, 0x91, 0xa1, 0x08, 0x23, 0x42, 0xb1, 0xc1, 0x15, 0x52, 0xd1, 0xf0, 0x24, 0x33, 0x62, 0x72,
           0x82, 0x09, 0x0a, 0x16, 0x17, 0x18, 0x19, 0x1a, 0x25, 0x26, 0x27, 0x28, 0x29, 0x2a, 0x34, 0x35, 0x36, 0x37,
           0x38, 0x39, 0x3a] + _rng(0x43, 0x4a) + _rng(0x53, 0x5a) + _rng(0x63, 0x6a) + _rng(0x73, 0x7a) +
          _rng(0x83, 0x8a) + _rng(0x92, 0x9a) + _rng(0xa2, 0xaa) + _rng(0xb2, 0xba) + _rng(0xc2, 0xca) +
          _rng(0xd2, 0xda) + _rng(0xe1, 0xea) + _rng(0xf1, 0xfa))
AC_CHR = ([0, 2, 1, 2, 4, 4, 3, 4, 7, 5, 4, 4, 0, 1, 2, 0x77],
          [0x00, 0x01, 0x02, 0x03, 0x11, 0x04, 0x05, 0x21, 0x31, 0x06, 0x12, 0x41, 0x51, 0x07, 0x61, 0x71, 0x13, 0x22,
           0x32, 0x81, 0x08, 0x14, 0x42, 0x91, 0xa1, 0xb1, 0xc1, 0x09, 0x23, 0x33, 0x52, 0xf0, 0x15, 0x62, 0x72, 0xd1,
           0x0a, 0x16, 0x24, 0x34, 0xe1, 0x25, 0xf1, 0x17, 0x18, 0x19, 0x1a, 0x26, 0x27, 0x28, 0x29, 0x2a, 0x35, 0x36,
           0x37, 0x38, 0x39, 0x3a] + _rng(0x43, 0x4a) + _rng(0x53, 0x5a) + _rng(0x63, 0x6a) + _rng(0x73, 0x7a) +
          _rng(0x82, 0x8a) + _rng(0x92, 0x9a) + _rng(0xa2, 0xaa) + _rng(0xb2, 0xba) + _rng(0xc2, 0xca) +
          _rng(0xd2, 0xda) + _rng(0xe2, 0xea) + _rng(0xf2, 0xfa))


def _seg(marker, body):
    return struct.pack(">BBH", 0xFF, marker, len(body) + 2) + body


def std_dht():
    out = b""
    for cls_id, (bits, vals) in ((0x00, DC_LUM), (0x10, AC_LUM), (0x01, DC_CHR), (0x11, AC_CHR)):
        out += _seg(0xC4, bytes([cls_id]) + bytes(bits) + bytes(vals))
    return out


def std_dqt(quality=90):
    s = 5000 // quality if quality < 50 else 200 - 2 * quality
    out = b""
    for tid, tab in ((0, Q_LUM), (1, Q_CHR)):
        q = [max(1, min(255, (tab[ZZ[k]] * s + 50) // 100)) for k in range(64)]
        out += _seg(0xDB, bytes([tid]) + bytes(q))
    return out


class Jpeg(object):
    """Parsed segments of a (possibly damaged) JPEG."""
    def __init__(self, b, start=0):
        self.b = b; self.segs = []; self.sof = None; self.dht = {}; self.dqt = set(); self.dri = 0
        self.scans = []         # (sos segment start, data start, data end, ended_with_marker)
        self.eoi = None; self.error = None; self.progressive = False
        self._parse(start)

    def _parse(self, i):
        b = self.b; n = len(b)
        if b[i:i + 2] != b"\xff\xd8":
            self.error = "no start marker"; return
        i += 2
        while i < n:
            if b[i] != 0xFF:
                self.error = "damaged after the picture data" if self.scans else "header damaged"; return
            while i < n and b[i] == 0xFF:
                i += 1
            if i >= n:
                break
            m = b[i]; i += 1
            if m == 0xD9:
                self.eoi = i - 2; return
            if 0xD0 <= m <= 0xD7 or m == 0x01:
                continue
            if i + 2 > n:
                self.error = "cut off"; return
            L = struct.unpack(">H", b[i:i + 2])[0]
            if L < 2 or i + L > n:
                self.error = "cut off" if i + L > n else (
                    "damaged after the picture data" if self.scans else "header damaged"); return
            body = b[i + 2:i + L]
            self.segs.append((m, i - 2, i + L))
            if m in SOF_MARKERS:
                if len(body) < 6:
                    self.error = "header damaged"; return
                p, Y, X, nc = struct.unpack(">BHHB", body[:6])
                comps = []
                for k in range(nc):
                    c = body[6 + 3 * k:9 + 3 * k]
                    if len(c) < 3:
                        self.error = "header damaged"; return
                    comps.append((c[0], c[1] >> 4, c[1] & 15, c[2]))
                self.sof = (m, p, Y, X, comps)
                self.progressive = m in (0xC2, 0xC6, 0xCA, 0xCE)
            elif m == 0xC4:
                j = 0
                while j + 17 <= len(body):
                    tc = body[j]; bits = list(body[j + 1:j + 17]); cnt = sum(bits)
                    vals = list(body[j + 17:j + 17 + cnt])
                    if len(vals) < cnt:
                        self.error = "header damaged"; return
                    self.dht[(tc >> 4, tc & 15)] = (bits, vals); j += 17 + cnt
            elif m == 0xDB:
                j = 0
                while j < len(body):
                    pq = body[j] >> 4; self.dqt.add(body[j] & 15); j += 1 + 64 * (2 if pq else 1)
            elif m == 0xDD and len(body) >= 2:
                self.dri = struct.unpack(">H", body[:2])[0]
            elif m == 0xDA:
                ds = i + L
                # entropy-coded data runs until a marker other than a stuffed 0xFF00 or a restart marker
                j = ds
                while True:
                    j = b.find(b"\xff", j)
                    if j < 0 or j + 1 >= n:
                        self.scans.append((i - 2, ds, n, False)); return
                    c = b[j + 1]
                    if c == 0x00 or 0xD0 <= c <= 0xD7 or c == 0xFF:
                        j += 1 if c == 0xFF else 2; continue
                    break
                self.scans.append((i - 2, ds, j, True))
                i = j; continue
            i += L
        if self.eoi is None and not self.error:
            self.error = "cut off"


def _lookup(bits, vals):
    """65536-entry table: next 16 bits -> (code length, value); None = invalid code."""
    tab = [None] * 65536
    code = 0; k = 0
    for ln in range(1, 17):
        for _ in range(bits[ln - 1]):
            if k >= len(vals):
                return tab
            shift = 16 - ln
            start = code << shift
            entry = (ln, vals[k])
            for x in range(start, start + (1 << shift)):
                tab[x] = entry
            code += 1; k += 1
        code <<= 1
    return tab


def decode_scan(j, deadline=None):
    """Count the 8x8 blocks of a baseline, interleaved scan that decode cleanly.
    Returns (good MCUs, total MCUs, byte offset where good data ends, reason) or None if not measurable."""
    if not j.sof or j.progressive or not j.scans or j.sof[0] not in (0xC0, 0xC1):
        return None
    sos_start, ds, de, _ = j.scans[0]
    b = j.b
    L = struct.unpack(">H", b[sos_start + 2:sos_start + 4])[0]
    hdr = b[sos_start + 4:sos_start + 2 + L]
    ns = hdr[0]
    _, _, Y, X, comps = j.sof
    if Y == 0 or X == 0:
        return None
    cinfo = dict((c[0], c) for c in comps)
    hmax = max(c[1] for c in comps); vmax = max(c[2] for c in comps)
    order = []
    for k in range(ns):
        cid, t = hdr[1 + 2 * k], hdr[2 + 2 * k]
        c = cinfo.get(cid)
        if not c:
            return None
        order.append((c[1] * c[2] if ns > 1 else 1, t >> 4, t & 15))
    tabs = {}
    for (_, td, ta) in order:
        if (0, td) not in j.dht or (1, ta) not in j.dht:
            return None
        tabs.setdefault((0, td), _lookup(*j.dht[(0, td)]))
        tabs.setdefault((1, ta), _lookup(*j.dht[(1, ta)]))
    if ns > 1:
        total = ((X + 8 * hmax - 1) // (8 * hmax)) * ((Y + 8 * vmax - 1) // (8 * vmax))
    else:
        c = cinfo[hdr[1]]
        total = ((-(-X * c[1] // hmax) + 7) // 8) * ((-(-Y * c[2] // vmax) + 7) // 8)
    blocks = [(tabs[(0, td)], tabs[(1, ta)]) for (cnt, td, ta) in order for _ in range(cnt)]
    ri = j.dri
    data = b[ds:de]
    n = len(data)
    pos = 0; acc = 0; nb = 0; mcus = 0; past_end = 0
    last_good_pos = 0
    t0 = time.time()
    while mcus < total:
        if ri and mcus and mcus % ri == 0:
            # restart marker: realign to a byte and expect FF Dn
            nb = 0; acc = 0
            k = data.find(b"\xff", pos)
            while k >= 0 and k + 1 < n and data[k + 1] == 0:
                k = data.find(b"\xff", k + 2)
            if k < 0 or k + 1 >= n or not (0xD0 <= data[k + 1] <= 0xD7):
                return (mcus, total, ds + last_good_pos, "cut off" if k < 0 or k + 1 >= n else "damaged")
            pos = k + 2
        try:
            for dct, act in blocks:
                # DC
                while nb < 16:
                    if pos < n:
                        c = data[pos]; pos += 1
                        if c == 0xFF:
                            if pos < n and data[pos] == 0: pos += 1
                            else:
                                pos -= 1; c = 0xFF; past_end += 1
                                if past_end > 8: raise EOFError
                    else:
                        c = 0xFF; past_end += 1
                        if past_end > 8: raise EOFError
                    acc = ((acc << 8) | c) & 0xFFFFFFFF; nb += 8
                e = dct[(acc >> (nb - 16)) & 0xFFFF]
                if e is None: raise ValueError
                nb -= e[0]; s = e[1]
                if s > 11: raise ValueError
                if s:
                    while nb < s:
                        if pos < n:
                            c = data[pos]; pos += 1
                            if c == 0xFF:
                                if pos < n and data[pos] == 0: pos += 1
                                else:
                                    pos -= 1; past_end += 1
                                    if past_end > 8: raise EOFError
                        else:
                            c = 0xFF; past_end += 1
                            if past_end > 8: raise EOFError
                        acc = ((acc << 8) | c) & 0xFFFFFFFF; nb += 8
                    nb -= s
                k = 1
                while k < 64:
                    while nb < 16:
                        if pos < n:
                            c = data[pos]; pos += 1
                            if c == 0xFF:
                                if pos < n and data[pos] == 0: pos += 1
                                else:
                                    pos -= 1; past_end += 1
                                    if past_end > 8: raise EOFError
                        else:
                            c = 0xFF; past_end += 1
                            if past_end > 8: raise EOFError
                        acc = ((acc << 8) | c) & 0xFFFFFFFF; nb += 8
                    e = act[(acc >> (nb - 16)) & 0xFFFF]
                    if e is None: raise ValueError
                    nb -= e[0]; rs = e[1]; r = rs >> 4; s = rs & 15
                    if s == 0:
                        if r == 15: k += 16; continue
                        break
                    k += r
                    if k > 63: raise ValueError
                    if s > 10: raise ValueError
                    while nb < s:
                        if pos < n:
                            c = data[pos]; pos += 1
                            if c == 0xFF:
                                if pos < n and data[pos] == 0: pos += 1
                                else:
                                    pos -= 1; past_end += 1
                                    if past_end > 8: raise EOFError
                        else:
                            c = 0xFF; past_end += 1
                            if past_end > 8: raise EOFError
                        acc = ((acc << 8) | c) & 0xFFFFFFFF; nb += 8
                    nb -= s
                    k += 1
                if k > 64: raise ValueError
        except EOFError:
            return (mcus, total, ds + last_good_pos, "cut off")
        except (ValueError, IndexError):
            return (mcus, total, ds + last_good_pos, "damaged")
        if past_end:
            return (mcus, total, ds + last_good_pos, "cut off")
        mcus += 1
        last_good_pos = pos
        if deadline and (mcus & 1023) == 0 and time.time() > deadline:
            # out of time: estimate from the bytes used so far
            per = pos / float(mcus)
            est = min(total, int(n / per)) if per else mcus
            return (est, total, ds + n, "estimated")
    return (mcus, total, ds + last_good_pos, None)


def check_jpeg(path):
    b = read_all(path, 1 << 30)
    j = Jpeg(b)
    if j.error == "no start marker":
        return ["the start of the photo is damaged"]
    if j.error == "header damaged":
        return ["the photo's header is damaged"]
    if not j.sof or not j.scans:
        return ["part of the photo's header is missing"]
    if not j.dht and not j.progressive:
        return ["part of the photo's header is missing"]
    if j.error == "damaged after the picture data":
        return ["the photo is damaged part-way through"]
    if j.error == "cut off" or j.eoi is None:
        # zero padding after a complete image is normal for some cameras, a missing end is not
        return ["the photo was cut off before the end"]
    # a bad spot on a drive or card reads back as zeros. Only a photo whose own codes write a plain area that way can hold them
    if not j.progressive and any(b.find(bytes(64), ds, de) >= 0 for _, ds, de, _ in j.scans) and \
            not all((_lookup(*t)[0] or (0, 1))[1] == 0 for t in j.dht.values()):
        return ["part of the picture is blank, which is what a failing drive or memory card leaves"]
    return []


def _find_ref_jpeg(path, want_sof=None):
    """A healthy photo from the same folder, preferably the same size, to borrow a header from."""
    folder = os.path.dirname(os.path.abspath(path))
    best = None
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return None
    me = os.path.basename(path)
    for n in names:
        if n == me or "(repaired" in n or not n.lower().endswith((".jpg", ".jpeg", ".jpe")):
            continue
        p = os.path.join(folder, n)
        try:
            if os.path.getsize(p) > 64 << 20:
                continue
            with open(p, "rb") as f:
                b = f.read(256 << 10)
        except OSError:
            continue
        j = Jpeg(b)
        if not j.sof or not j.dht or not j.dqt:
            continue
        score = 1
        if want_sof and j.sof[2:4] == want_sof[2:4]:
            score += 10
        if best is None or score > best[0]:
            best = (score, p)
        if score > 10:
            break
    return best[1] if best else None


def _tables_only(j):
    """DQT, SOF, DHT and DRI segments, in a sensible order (EXIF and thumbnails left out)."""
    keep = []
    for m, s, e in j.segs:
        if m in (0xDB, 0xC4, 0xDD) or m in SOF_MARKERS:
            keep.append((m, j.b[s:e]))
    order = {0xDB: 0, 0xDD: 3}
    keep.sort(key=lambda x: order.get(x[0], 1 if x[0] in SOF_MARKERS else 2))
    return keep


def _salvage_segments(b):
    """Valid-looking table segments found anywhere before the picture data (for a smashed header)."""
    segs = {}; sos = None
    for m in re.finditer(rb"\xff([\xc0-\xc3\xc4\xdb\xdd\xda])", b[:1 << 20]):
        i = m.start(); mk = b[i + 1]
        if i + 4 > len(b):
            continue
        L = struct.unpack(">H", b[i + 2:i + 4])[0]
        if L < 4 or i + 2 + L > len(b):
            continue
        body = b[i + 4:i + 2 + L]
        if mk == 0xDB and L in (67, 132, 197, 262) and body[0] & 0xEE == 0:
            segs.setdefault("dqt", []).append(b[i:i + 2 + L])
        elif mk == 0xC4:
            bits = body[1:17]
            if len(bits) == 16 and body[0] in (0, 1, 0x10, 0x11, 2, 3, 0x12, 0x13) and 17 + sum(bits) <= len(body):
                segs.setdefault("dht", []).append(b[i:i + 2 + L])
        elif mk in (0xC0, 0xC1, 0xC2) and L in (11, 17) and body[0] == 8:
            Y, X = struct.unpack(">HH", body[1:5])
            if 0 < X < 65000 and 0 < Y < 65000:
                segs["sof"] = [b[i:i + 2 + L]]
        elif mk == 0xDD and L == 4:
            segs["dri"] = [b[i:i + 2 + L]]
        elif mk == 0xDA and L in (8, 10, 12) and body[0] in (1, 3) and L == 6 + 2 * body[0]:
            sos = i
            break
    return segs, sos


def repair_jpeg(path, name_for, ref=None, note=None):
    b = read_all(path, 1 << 30)
    out = name_for(".jpg")
    notes = []
    start = b.find(b"\xff\xd8\xff")
    j = Jpeg(b, start) if 0 <= start < 4096 else None
    rebuilt_header = False
    if j is None or j.error in ("no start marker", "header damaged") or not j.sof or not j.scans \
            or (not j.dht and not j.progressive):
        # ---- rebuild the header
        segs, sos = _salvage_segments(b)
        if sos is None:
            raise Plain("the start of the photo's picture data could not be found, so the header can't be rebuilt")
        own_sof = segs.get("sof", [None])[0]
        refp = ref if (ref and os.path.isfile(ref)) else None
        refj = None
        if not (segs.get("dqt") and segs.get("dht") and own_sof):
            want = None
            if own_sof:
                Y, X = struct.unpack(">HH", own_sof[5:9]); want = (None, None, Y, X)
            refp = refp or _find_ref_jpeg(path, want)
            if refp:
                rb = read_all(refp, 64 << 20)
                refj = Jpeg(rb, max(0, rb.find(b"\xff\xd8")))
                if not refj.sof or not refj.dht:
                    refj = None
        header = b"\xff\xd8"
        if segs.get("dqt"):
            header += b"".join(segs["dqt"])
        elif refj:
            header += b"".join(s for m, s in _tables_only(refj) if m == 0xDB)
        else:
            header += std_dqt()
        if own_sof:
            header += own_sof
        elif refj:
            header += next(s for m, s in _tables_only(refj) if m in SOF_MARKERS)
        else:
            raise Plain("the photo's size was lost with its header; copy a good photo from the same camera into the "
                        "same folder and try again")
        if segs.get("dht"):
            header += b"".join(segs["dht"])
        elif refj:
            header += b"".join(s for m, s in _tables_only(refj) if m == 0xC4)
        else:
            header += std_dht()
        if segs.get("dri"):
            header += segs["dri"][0]
        elif refj and refj.dri and not segs.get("dht"):
            header += struct.pack(">BBHH", 0xFF, 0xDD, 4, refj.dri)
        b = header + b[sos:]
        j = Jpeg(b)
        # the colour sampling is the one thing a borrowed header can get wrong: try the common ones
        if j.sof and len(j.sof[4]) == 3 and not j.progressive:
            def score(jj):
                m = decode_scan(jj, deadline=time.time() + 8)
                return (m[0] / float(m[1])) if m and m[1] else 0
            best = (score(j), b, j)
            if best[0] < 0.98:
                sof_at = next(s_ for m_, s_, e_ in j.segs if m_ in SOF_MARKERS)
                for hv in (0x22, 0x21, 0x11, 0x12):
                    if b[sof_at + 11] == hv:
                        continue
                    b2 = bytearray(b); b2[sof_at + 11] = hv
                    for k in (1, 2):
                        b2[sof_at + 11 + 3 * k] = 0x11
                    j2 = Jpeg(bytes(b2)); sc = score(j2)
                    if sc > best[0]:
                        best = (sc, bytes(b2), j2)
                if best[1] is not b:
                    notes.append("the colour sampling had to be guessed")
                b, j = best[1], best[2]
        rebuilt_header = True
        notes.append("rebuilt the start of the photo" + (" with help from another photo by the same camera" if refj else ""))
        if not segs.get("dqt") and not refj:
            notes.append("colours and brightness may be a little off")
    elif start > 0:
        b = b[start:]; j = Jpeg(b)
    # ---- measure and close
    m = decode_scan(j, deadline=time.time() + 60)
    if j.eoi is not None and (m is None or m[3] is None):
        if not rebuilt_header:
            body = b[:j.eoi + 2]
            write_atomic(out, body)
            return Outcome("repaired", "The photo's structure was tidied; all of it is there.", 1.0, [out], notes)
        write_atomic(out, b[:j.eoi + 2])
        return Outcome("repaired", "Rebuilt the photo's header: all of the picture is there.", 1.0, [out], notes)
    if m is not None:
        good, total, endpos, why = m
        if why == "damaged" and endpos >= j.scans[0][2] - 2048 and j.eoi is None:
            why = "cut off"      # the decoder only stumbled on the last, half-written bytes
        frac = good / float(total) if total else 0
        if good == 0:
            raise Plain("none of the picture data could be read")
        if why == "damaged" and not j.dri:
            body = b[:endpos]
            notes.append("the picture data is damaged from there on; the rest would only show as smeared colours")
        else:
            body = b[:j.scans[0][2]] if why != "cut off" else b[:endpos]
            body = body.rstrip(b"\x00") if len(body) - len(body.rstrip(b"\x00")) > 16 else body
        if body[-2:] == b"\xff\xd9":
            body = body[:-2]
        write_atomic(out, body + b"\xff\xd9")
        if frac >= 0.999:
            return Outcome("repaired", "Closed off the photo properly: all of the picture is there.", 1.0, [out], notes)
        msg = "Saved the top %s of the photo; the rest %s (it shows as grey)." % (
            pct(frac), "was missing from the file" if why in ("cut off", "estimated") else "was damaged")
        return Outcome("partial", msg, frac, [out], notes)
    # progressive or unusual: close it off and let the viewer show what it can
    last = j.scans[-1] if j.scans else None
    if not last:
        raise Plain("no picture data was found")
    body = b[:last[2]].rstrip(b"\x00")
    if body[-2:] == b"\xff\xd9":
        body = body[:-2]
    write_atomic(out, body + b"\xff\xd9")
    scans = len(j.scans)
    msg = "Closed off the photo so it opens"
    if j.progressive:
        msg += " (%d of its detail passes were saved; a cut-off photo of this kind can look blurry or blocky in places)" % max(1, scans - 1)
    return Outcome("partial", msg + ".", None, [out], notes)


# ================================================================ PNG

PNG_SIG = b"\x89PNG\r\n\x1a\n"
MAX_RAW = 1 << 30            # bigger pictures than this unpacked would fill the computer's memory
CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
ADAM7 = [(0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2)]


def _chunks(b):
    """[(type, data, crc_ok, complete)] with re-synchronisation after damage."""
    out = []
    i = 8
    n = len(b)
    while i + 8 <= n:
        L = struct.unpack(">I", b[i:i + 4])[0]; t = b[i + 4:i + 8]
        if re.match(rb"^[A-Za-z]{4}$", t) and i + 8 + L > n and L < (1 << 31):
            # the file ends inside this chunk: keep what is there
            out.append((t.decode("ascii"), b[i + 8:], False, False))
            break
        if not re.match(rb"^[A-Za-z]{4}$", t):
            # lost track: look for the next known chunk name with a sensible length in front of it
            m = re.compile(rb"IDAT|IEND|IHDR|PLTE|tRNS|tEXt|zTXt|iTXt|pHYs|gAMA|sRGB|iCCP|cHRM|bKGD|tIME").search(b, i + 5)
            if not m:
                break
            i = m.start() - 4; continue
        data = b[i + 8:i + 8 + L]
        complete = len(data) == L and i + 12 + L <= n
        crc_ok = complete and struct.unpack(">I", b[i + 8 + L:i + 12 + L])[0] == (zlib.crc32(t + data) & 0xFFFFFFFF)
        out.append((t.decode("ascii"), data, crc_ok, complete))
        if t == b"IEND":
            break
        i += 12 + L
    return out


def _png_need(w, h, depth, ctype, interlace):
    ch = CHANNELS.get(ctype)
    if not ch:
        return None, None
    def stride(width):
        return (width * ch * depth + 7) // 8
    if not interlace:
        return h * (1 + stride(w)), 1 + stride(w)
    tot = 0
    for x0, y0, dx, dy in ADAM7:
        pw = (w - x0 + dx - 1) // dx if w > x0 else 0
        ph = (h - y0 + dy - 1) // dy if h > y0 else 0
        if pw and ph:
            tot += ph * (1 + stride(pw))
    return tot, None


def _inflate_count(data, need):
    """How many of the `need` bytes can be unpacked, without keeping them."""
    d = zlib.decompressobj(); got = 0
    try:
        for i in range(0, len(data), 1 << 16):
            got += len(d.decompress(data[i:i + (1 << 16)]))
            if d.eof or got >= need:
                break
    except zlib.error:
        return None
    return got


def _inflate_partial(data, limit):
    return inflate_salvage(data, 15, limit)


def _png_parse(b):
    if b[:8] != PNG_SIG:
        k = b.find(b"IHDR")
        if k < 0 or k > 64:
            raise Plain("the start of the picture is missing, so its size is unknown")
        b = PNG_SIG + b[k - 4:]
    ch = _chunks(b)
    ihdr = next((c for c in ch if c[0] == "IHDR" and len(c[1]) == 13), None)
    if not ihdr:
        raise Plain("the start of the picture is missing or damaged, so its size is unknown")
    w, h, depth, ctype, comp, filt, inter = struct.unpack(">IIBBBBB", ihdr[1])
    return b, ch, (w, h, depth, ctype, inter)


def check_png(path):
    b = read_all(path, 1 << 30)
    problems = []
    if b[:8] != PNG_SIG:
        problems.append("the picture's signature is damaged")
    try:
        b, ch, (w, h, depth, ctype, inter) = _png_parse(b)
    except Plain as e:
        return [str(e)]
    if ch and ch[0][0] == "CgBI":
        return []               # Apple's own PNG variant from iPhone apps: unusual, not damaged
    if not ch or ch[-1][0] != "IEND":
        problems.append("the picture was cut off before the end")
    need, _ = _png_need(w, h, depth, ctype, inter)
    if need:
        idat = b"".join(c[1] for c in ch if c[0] == "IDAT")
        got = _inflate_count(idat, need)
        if got is None:
            got = len(_inflate_partial(idat, min(need, MAX_RAW))[0])
        if got < min(need, MAX_RAW):
            problems.append("%s of the picture can still be read" % pct(got / float(need)))
    if any(not c[2] for c in ch) and not problems:
        problems.append("part of the picture is damaged")
    return problems


def repair_png(path, name_for, note=None):
    b0 = read_all(path, 1 << 30)
    out = name_for(".png")
    b, ch, (w, h, depth, ctype, inter) = _png_parse(b0)
    need, stride = _png_need(w, h, depth, ctype, inter)
    if not need:
        raise Plain("the picture's header has impossible values")
    if need > MAX_RAW:
        raise Plain("the picture says it is %d by %d pixels, which is too big to repair here" % (w, h))
    notes = []
    idat = b"".join(c[1] for c in ch if c[0] == "IDAT")
    raw, _ = _inflate_partial(idat, need)
    full = len(raw) >= need; exact = idat[-4:] == struct.pack(">I", zlib.adler32(raw) & 0xFFFFFFFF)      # the picture carries its own sum of its dots
    frac = min(1.0, len(raw) / float(need))
    new_h = h
    if len(raw) < need:
        if not inter:
            rows = len(raw) // stride
            for r in range(rows):           # a row with an impossible filter type marks where damage starts
                if raw[r * stride] > 4:
                    rows = r; break
            if rows == 0:
                raise Plain("none of the picture's rows could be unpacked")
            raw = raw[:rows * stride]; new_h = rows
            frac = rows / float(h)
        else:
            raw = raw + b"\x00" * (need - len(raw))
            notes.append("this is an interlaced picture: the missing part shows as black/transparent")
    else:
        # validate filter bytes on complete data too
        if not inter:
            for r in range(h):
                if raw[r * stride] > 4:
                    raw = raw[:r * stride]; new_h = r; frac = r / float(h); break
            if new_h == 0:
                raise Plain("the picture data is damaged from the very first row")
    def chunk(t, data):
        t = t.encode("ascii")
        return struct.pack(">I", len(data)) + t + data + struct.pack(">I", zlib.crc32(t + data) & 0xFFFFFFFF)
    parts = [PNG_SIG, chunk("IHDR", struct.pack(">IIBBBBB", w, new_h, depth, ctype, 0, 0, inter))]
    dropped = 0
    for t, data, ok, complete in ch:
        if t in ("IHDR", "IDAT", "IEND"):
            continue
        if t == "PLTE" or (ok and complete):
            parts.append(chunk(t, data))
        else:
            dropped += 1
    comp = zlib.compress(raw, 9)
    for i in range(0, len(comp), 1 << 16):
        parts.append(chunk("IDAT", comp[i:i + (1 << 16)]))
    parts.append(chunk("IEND", b""))
    write_atomic(out, b"".join(parts))
    if dropped:
        notes.append("left out %d damaged extra part%s (text or colour notes, not the picture)" % (dropped, "" if dropped == 1 else "s"))
    if full and new_h == h:
        if exact:
            return Outcome("repaired", "All of the picture is there.", 1.0, [out], notes)
        return Outcome("partial", "Saved the whole picture, but some of it may show wrong colours or lines.", None, [out], notes)
    if inter:
        return Outcome("partial", "Saved %s of the picture data." % pct(frac), frac, [out], notes)
    return Outcome("partial", "Saved the top %d of %d rows (%s of the picture); the rest was %s." % (
        new_h, h, pct(frac), "missing" if ch[-1][0] != "IEND" else "damaged"), frac, [out], notes)
