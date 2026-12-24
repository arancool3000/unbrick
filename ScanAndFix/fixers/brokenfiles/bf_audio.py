"""MP3 and WAV repair (standard library only).

MP3: keep every audio frame that is intact, skip damaged stretches (re-synchronising on three good frames in
a row), drop a damaged ID3 tag or cut-off last frame, and correct the VBR header (Xing/Info) so players
show the right length and can seek.
WAV: rewrite the header from what is really in the file: a recording that stopped suddenly (battery, crash)
usually says it holds 0 bytes of sound. Without a usable format header, one is borrowed from another WAV in
the same folder (--ref) or the common CD format is assumed (and said so).
"""
import os, struct

from bf_common import REST, Outcome, Plain, Fine, Data, copy_range, duration, pct, write_atomic

BR = {
    (3, 3): [0, 32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448],
    (3, 2): [0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384],
    (3, 1): [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320],
    (2, 3): [0, 32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256],
    (2, 2): [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],
    (2, 1): [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],
}
SR = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}


def frame(h, i):
    """(length, samples, key, sample rate) of an MPEG audio frame header at i, or None."""
    if i + 4 > len(h):
        return None
    b0, b1, b2, b3 = h[i], h[i + 1], h[i + 2], h[i + 3]
    if b0 != 0xFF or (b1 & 0xE0) != 0xE0:
        return None
    ver = (b1 >> 3) & 3; layer = (b1 >> 1) & 3; bri = b2 >> 4; sri = (b2 >> 2) & 3; pad = (b2 >> 1) & 1
    if ver == 1 or layer == 0 or bri in (0, 15) or sri == 3:
        return None
    if (b3 & 3) == 2:            # reserved emphasis
        return None
    br = BR[(3 if ver == 3 else 2, layer)][bri] * 1000
    sr = SR[ver][sri]
    if layer == 3:      # layer I
        ln = (12 * br // sr + pad) * 4; spf = 384
    elif layer == 2:    # layer II
        ln = 144 * br // sr + pad; spf = 1152
    else:               # layer III
        ln = (144 if ver == 3 else 72) * br // sr + pad; spf = 1152 if ver == 3 else 576
    if ln < 21:
        return None
    return ln, spf, (ver, layer, sri, b3 >> 6 == 3), sr


def find_chain(h, start, end, key=None, need=3):
    """First position in [start, end) where `need` frames follow each other exactly."""
    i = start
    end = min(end, len(h))
    while i < end:
        i = h.find(b"\xff", i, end)
        if i < 0:
            return None
        f = frame(h, i)
        if f and (key is None or f[2][:3] == key[:3]):
            j = i; ok = True; k0 = f[2][:3]
            for _ in range(need):
                g = frame(h, j)
                if not g or g[2][:3] != k0:
                    ok = j >= len(h) and _ > 0      # the very end of the file is fine
                    break
                j += g[0]
            if ok:
                return i
        i += 1
    return None


def _id3v2(h):
    """Length of a valid ID3v2 tag at the start (0 if none), or -1 if it is damaged."""
    if h[:3] != b"ID3":
        return 0
    if len(h) < 10 or any(c & 0x80 for c in h[6:10]) or h[3] > 4:
        return -1
    size = (h[6] << 21) | (h[7] << 14) | (h[8] << 7) | h[9]
    total = 10 + size + (10 if h[5] & 0x10 else 0)
    return total if total <= len(h) else -1


def analyse_mp3(h):
    tag = _id3v2(h)
    problems = []
    start = tag if tag > 0 else 0
    if tag < 0:
        problems.append("the song information tag (ID3) at the start is damaged")
    first = find_chain(h, start, len(h))
    if first is None:
        return None, ["no MPEG audio could be found"]
    if first - start > 32 and not h[start:first].strip(b"\x00"):
        pass
    elif first - start > 4096:
        problems.append("the start of the audio is damaged")
    key = frame(h, first)[2]
    end = len(h)
    tail_tag = None
    if end >= 128 and h[end - 128:end - 125] == b"TAG":
        tail_tag = (end - 128, end); end -= 128
    if h[end - 9:end] == b"LYRICS200" and h[end - 15:end - 9].isdigit():      # song words stored after the sound
        end = max(first, end - 15 - int(h[end - 15:end - 9]))
    ape = h.rfind(b"APETAGEX", max(0, end - 65536), end)
    if ape > 0:
        if ape + 32 <= end:           # the end block says how long the tag in front of it is
            size, _, fl = struct.unpack("<III", h[ape + 12:ape + 24])
            if not fl & 0x20000000 and 32 <= size <= ape + 32 - first:
                ape = ape + 32 - size
                if h[ape - 32:ape - 24] == b"APETAGEX": ape -= 32
        end = ape
    frames = []; skipped = []; i = first; cut = False
    while i < end:
        f = frame(h, i)
        if f and f[2][:3] == key[:3]:
            if i + f[0] > end:
                cut = True; break
            frames.append((i, f[0], f[1], f[3])); i += f[0]; continue
        j = find_chain(h, i + 1, end, key)
        if j is None:
            rest = h[i:end]
            if rest.strip(b"\x00\xff") and len(rest) > 512:
                skipped.append((i, end))
            break
        skipped.append((i, j)); i = j
    if skipped:
        problems.append("%d damaged stretch%s inside the audio" % (len(skipped), "" if len(skipped) == 1 else "es"))
    # VBR header
    xing = None
    if frames:
        p0, l0 = frames[0][0], frames[0][1]
        k = h.find(b"Xing", p0, p0 + 64); k2 = h.find(b"Info", p0, p0 + 64)
        k = k if k >= 0 else k2
        if k >= 0:
            flags = struct.unpack(">I", h[k + 4:k + 8])[0]
            fr = struct.unpack(">I", h[k + 8:k + 12])[0] if flags & 1 else None
            xing = (k, flags, fr); have = len(frames) - 1
            if fr is not None and fr > have + 1 and not skipped:
                problems.append("the end of it is missing (%s of %s is there)" % (
                    duration(have * frames[0][2] / float(frames[0][3])), duration(fr * frames[0][2] / float(frames[0][3]))))
            elif fr is not None and abs(fr - have) > 1:
                problems.append("the length stored in the file is wrong (%s instead of %s)" % (
                    duration(fr * frames[0][2] / float(frames[0][3])),
                    duration((len(frames) - 1) * frames[0][2] / float(frames[0][3]))))
        elif h.find(b"VBRI", p0, p0 + 64) >= 0:
            xing = ("VBRI", 0, None)
    return {"tag": tag, "first": first, "frames": frames, "skipped": skipped, "xing": xing, "tail_tag": tail_tag,
            "cut": cut}, problems


def check_mp3(path):
    with Data(path) as d:
        a, problems = analyse_mp3(d.mm)
    if a and a["cut"] and not problems and not a["tail_tag"] and not (a["xing"] and a["xing"][2]):
        # a last frame that is only partly there is a fortieth of a second, and common in healthy files
        raise Fine("If the sound stops too early, the rest is not in this file: copy or download it again.")
    return problems


def repair_mp3(path, name_for, note=None):
    out = name_for(".mp3")
    with Data(path) as d:
        h = d.mm
        a, problems = analyse_mp3(h)
        if a is None or not a["frames"]:
            raise Plain("no playable MP3 audio was found in the file")
        frames = a["frames"]
        spf, sr = frames[0][2], frames[0][3]
        xing = a["xing"]
        audio_frames = frames[1:] if (xing and xing[0] != "VBRI" and xing[0] is not None) else frames
        expected = None
        if xing and xing[0] not in ("VBRI",) and xing[2]:
            expected = xing[2]
        skipped_bytes = sum(e - s for s, e in a["skipped"])
        if expected is None and skipped_bytes:
            avg = sum(f[1] for f in audio_frames) / float(len(audio_frames))
            expected = len(audio_frames) + int(skipped_bytes / avg)
        def writer(f):
            if a["tag"] > 0:
                f.write(h[:a["tag"]])
            pos0 = f.tell()
            fr_list = frames
            if xing and xing[0] == "VBRI":
                fr_list = frames[1:]     # Fraunhofer VBR header: easier to drop than to rebuild
            elif xing:
                # rewrite the Xing/Info header with the real frame count, byte count and seek table
                p0, l0 = frames[0][0], frames[0][1]
                first = bytearray(h[p0:p0 + l0])
                k, flags = xing[0] - p0, xing[1]
                total_bytes = sum(x[1] for x in frames)
                q = k + 8
                if flags & 1:
                    first[q:q + 4] = struct.pack(">I", len(frames) - 1); q += 4
                if flags & 2:
                    first[q:q + 4] = struct.pack(">I", total_bytes); q += 4
                if flags & 4:
                    toc = bytearray(100); acc = []; run_b = 0
                    for x in frames:
                        acc.append(run_b); run_b += x[1]
                    n = len(frames)
                    for t in range(100):
                        idx = min(n - 1, int(t / 100.0 * n))
                        toc[t] = min(255, int(256.0 * acc[idx] / max(1, total_bytes)))
                    first[q:q + 100] = toc
                f.write(bytes(first))
                fr_list = frames[1:]
            for (p, ln, _, _) in fr_list:
                f.write(h[p:p + ln])
            if a["tail_tag"]:
                s, e = a["tail_tag"]; f.write(h[s:e])
        write_atomic(out, writer)
    secs = len(audio_frames) * spf / float(sr)
    notes = []
    if a["tag"] < 0:
        notes.append("the damaged song information tag was left out (title/artist may be missing)")
    if a["skipped"]:
        notes.append("skipped %d damaged stretch%s (you may hear a small jump there)" % (
            len(a["skipped"]), "" if len(a["skipped"]) == 1 else "es"))
    frac = min(1.0, len(audio_frames) / float(expected)) if expected else 1.0
    lost = (expected - len(audio_frames)) * spf / float(sr) if expected else 0
    if lost <= 0.1 and not a["skipped"]:
        return Outcome("repaired", "All %s of the sound plays again." % duration(secs), 1.0, [out], notes)
    if a["skipped"]:
        msg = "Saved %s of sound%s." % (duration(secs), " (%s of it)" % pct(frac) if frac < 1 else "")
    else:
        msg = "Saved the first %s of %s. %s" % (duration(secs), duration(expected * spf / float(sr)), REST)
    return Outcome("partial", msg, frac, [out], notes)


# ================================================================ WAV

def _align(ch, bits, align):
    """Bytes per sample frame: the file's own number when it is possible (24-bit sound is often stored in 32)."""
    least = (bits + 7) // 8
    return align if align % ch == 0 and least <= align // ch <= 8 else ch * least


def _chunks(h, start=12):
    out = []; i = start; n = len(h)
    while i + 8 <= n:
        cid = bytes(h[i:i + 4]); size = struct.unpack("<I", h[i + 4:i + 8])[0]
        if not all(32 <= c < 127 for c in cid):
            break
        out.append((cid, i + 8, size))
        if cid == b"data":
            break       # data is normally last; its size may be garbage, so stop here
        i += 8 + size + (size & 1)
    return out


def _fmt_ok(body):
    if len(body) < 16:
        return None
    tag, ch, rate, brate, align, bits = struct.unpack("<HHIIHH", body[:16])
    if ch == 0 or ch > 32 or not (1000 <= rate <= 768000) or bits == 0 or bits > 64:
        return None
    return tag, ch, rate, brate, align, bits


def _ref_fmt(path, ref):
    cands = [ref] if ref else []
    folder = os.path.dirname(os.path.abspath(path))
    try:
        cands += [os.path.join(folder, n) for n in sorted(os.listdir(folder))
                  if n.lower().endswith(".wav") and n != os.path.basename(path) and "(repaired" not in n]
    except OSError:
        pass
    for c in cands:
        try:
            with open(c, "rb") as f:
                h = f.read(4096)
        except OSError:
            continue
        if h[:4] != b"RIFF":
            continue
        for cid, s, size in _chunks(h):
            if cid == b"fmt " and _fmt_ok(h[s:s + size]):
                return bytes(h[s:s + size]), c
    return None, None


def analyse_wav(h, size):
    problems = []
    riff = h[:4] == b"RIFF" and h[8:12] == b"WAVE"
    if not riff:
        problems.append("the start of the file (its header) is damaged")
    chunks = _chunks(h) if riff else []
    fmt = next(((s, sz) for cid, s, sz in chunks if cid == b"fmt "), None)
    data = next(((s, sz) for cid, s, sz in chunks if cid == b"data"), None)
    if not riff:
        k = h.find(b"fmt ", 0, 65536)
        if k >= 0:
            sz = struct.unpack("<I", h[k + 4:k + 8])[0]
            fmt = (k + 8, sz)
        k = h.find(b"data", 0, 65536)
        if k >= 0:
            data = (k + 8, struct.unpack("<I", h[k + 4:k + 8])[0])
    f = _fmt_ok(h[fmt[0]:fmt[0] + fmt[1]]) if fmt else None
    if fmt is None or f is None:
        problems.append("the sound format description is missing")
    if riff:
        rs = struct.unpack("<I", h[4:8])[0]
        if (rs + 8 > size + 1 or rs == 0) and not (data and 0 < size - data[0] < data[1] - 1):    # (said below)
            problems.append("the size stored in the header is wrong (the recording probably stopped suddenly)")
    if data is None:
        problems.append("the sound data's header is missing")
    else:
        avail = size - data[0]
        if data[1] == 0 and avail > 0:
            problems.append("the header says there is no sound, but there is")
        elif data[1] > avail + 1:
            problems.append("the end of the recording is missing")
    if f:
        tag, ch, rate, brate, align, bits = f
        if tag == 1 and (align != _align(ch, bits, align) or brate != rate * align):
            problems.append("the sound format numbers don't add up")
    return {"riff": riff, "fmt": fmt, "fmtv": f, "data": data, "chunks": chunks}, problems


def check_wav(path):
    with Data(path) as d:
        _, problems = analyse_wav(d.mm, d.size)
    return problems


def repair_wav(path, name_for, ref=None, note=None):
    out = name_for(".wav")
    notes = []
    with Data(path) as d:
        h = d.mm; size = d.size
        a, problems = analyse_wav(h, size)
        fmt_body = bytes(h[a["fmt"][0]:a["fmt"][0] + a["fmt"][1]]) if a["fmtv"] else None
        if fmt_body is None:
            fmt_body, src = _ref_fmt(path, ref)
            if fmt_body:
                notes.append("the sound format was taken from another recording in the same folder")
            else:
                fmt_body = struct.pack("<HHIIHH", 1, 2, 44100, 44100 * 4, 4, 16)
                notes.append("the sound format was lost, so CD quality was assumed; if it sounds wrong, copy a good "
                             "recording from the same device into the same folder and try again")
        tag, ch, rate, brate, align, bits = _fmt_ok(fmt_body)
        if tag == 1 or tag == 0xFFFE:
            align = _align(ch, bits, align); brate = rate * align
            fmt_body = struct.pack("<HHIIHH", tag, ch, rate, brate, align, bits) + fmt_body[16:]
        if a["data"]:
            ds, claimed = a["data"]
        else:
            # no data header: the sound starts after whatever header there was (or at the start)
            ds = (a["fmt"][0] + a["fmt"][1]) if a["fmt"] else (44 if size > 44 else 0)
            claimed = 0
        avail = size - ds
        if 0 < claimed <= avail:
            n = claimed
        else:
            n = avail
        n -= n % max(1, align)
        if n <= 0:
            raise Plain("there is no sound data in the file")
        extra = b""
        for cid, s, sz in a["chunks"]:
            if cid not in (b"fmt ", b"data") and s + sz <= ds and cid in (b"LIST", b"bext", b"cue ", b"smpl", b"iXML", b"cart"):
                body = bytes(h[s:s + sz])
                extra += cid + struct.pack("<I", sz) + body + (b"\x00" if sz & 1 else b"")
        hdr_fmt = b"fmt " + struct.pack("<I", len(fmt_body)) + fmt_body + (b"\x00" if len(fmt_body) & 1 else b"")
        riff_size = 4 + len(hdr_fmt) + len(extra) + 8 + n + (n & 1)
        def writer(f):
            f.write(b"RIFF" + struct.pack("<I", min(riff_size, 0xFFFFFFFF)) + b"WAVE" + hdr_fmt + extra)
            f.write(b"data" + struct.pack("<I", min(n, 0xFFFFFFFF)))
            if isinstance(h, (bytes, bytearray)):
                f.write(h[ds:ds + n])
            else:
                d.f.seek(0); copy_range(d.f, f, ds, n)
            if n & 1:
                f.write(b"\x00")
        write_atomic(out, writer)
    secs = n / float(brate) if brate else 0
    frac = None
    if claimed > avail + 1 and claimed != 0xFFFFFFFF:
        frac = n / float(claimed)
    if frac is not None and brate and (claimed - n) / float(brate) > 0.1:
        msg = "Saved the first %s of %s. %s" % (duration(secs), duration(claimed / float(brate)), REST[:-1])
        st = "partial"
    else:
        msg = "All %s of the sound plays again" % duration(secs)
        st = "repaired"; frac = 1.0
    return Outcome(st, msg + ".", frac, [out], notes)
