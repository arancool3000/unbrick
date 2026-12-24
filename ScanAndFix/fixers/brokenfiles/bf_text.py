"""Text files: mixed encodings, characters saved twice in the wrong encoding ("CafÃ©"), and blocks of zero
bytes left by a crash. The result is UTF-8 with the original line endings."""
import re

from bf_common import Outcome, Plain, read_all, write_atomic

MOJI = re.compile(u"[ÂÃÅâ][\u0080-¿ŒœŠšŸŽžƒˆ˜–—‘’‚“”„†‡•…‰‹›€™]")


def _cp1252(b):
    out = []
    for i in range(len(b)):
        c = b[i:i + 1]
        try:
            out.append(c.decode("cp1252"))
        except UnicodeDecodeError:
            out.append(c.decode("latin-1"))
    return "".join(out)


def _unmoji(s):
    """Undo UTF-8 that was read as Windows-1252 and saved again; only if it round-trips exactly."""
    if not MOJI.search(s):
        return s, False
    try:
        fixed = s.encode("cp1252").decode("utf-8")
        return fixed, fixed != s
    except (UnicodeEncodeError, UnicodeDecodeError):
        pass
    # mixed line: fix the runs that do round-trip
    changed = [False]
    def one(m):
        try:
            r = m.group(0).encode("cp1252").decode("utf-8")
            changed[0] = True
            return r
        except (UnicodeEncodeError, UnicodeDecodeError):
            return m.group(0)
    s2 = re.sub(u"[Â-ô][\u0080-¿ŒœŠšŸŽžƒˆ˜–—‘’‚“”„†‡•…‰‹›€™]{1,3}", one, s)
    return s2, changed[0]


def _utf16(b):
    if b[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return "utf-16"
    if len(b) > 64:
        if b[1::2].count(0) > len(b) * 0.4:
            return "utf-16-le"
        if b[0::2].count(0) > len(b) * 0.4:
            return "utf-16-be"
    return None


LOST = "the text that was in the gaps is gone; Deep Recovery may find an earlier copy"


def analyse(b):
    stats = {"zeros": 0, "zero_runs": 0, "legacy_lines": 0, "moji_lines": 0, "utf8_lines": 0, "utf16": None, "foreign": False}
    enc16 = _utf16(b)
    if enc16:
        stats["utf16"] = enc16
        t = b.decode(enc16, "replace")
        stats["zeros"] = t.count("\x00")
        stats["zero_runs"] = len(re.findall("\x00{8,}", t))
        return stats
    stats["zeros"] = b.count(b"\x00")
    stats["zero_runs"] = len(re.findall(b"\x00{8,}", b)) if stats["zeros"] else 0
    try:
        if not MOJI.search(b.decode("utf-8")):
            return stats               # all of it is ordinary text: no need to look at each line
    except UnicodeDecodeError:
        pass
    single = high = 0
    for line in b.split(b"\n"):
        if not line:
            continue
        try:
            s = line.decode("utf-8")
            if any(ord(c) > 127 for c in s):
                stats["utf8_lines"] += 1
            if MOJI.search(s) and _unmoji(s)[1]:
                stats["moji_lines"] += 1
        except UnicodeDecodeError:
            stats["legacy_lines"] += 1
            for m in re.findall(b"[\x80-\xff]+", line):
                high += len(m); single += len(m) == 1
    # an accent here and there is the old Western encoding; long runs are Russian, Chinese, Japanese..., which can't be
    # told apart safely, so they are never converted
    stats["foreign"] = single * 2 < high
    return stats


def check(path):
    b = read_all(path, 512 << 20)
    s = analyse(b)
    p = []
    if s["zeros"] and (s["zero_runs"] or s["zeros"] > 16):
        p.append("it has empty gaps inside, left by a crash or power cut")
    if s["legacy_lines"] and s["utf8_lines"] and not s["foreign"]:
        p.append("%d line%s of it were saved in an older format, so accents look wrong" % (
            s["legacy_lines"], "" if s["legacy_lines"] == 1 else "s"))
    if s["moji_lines"] and not s["foreign"]:
        p.append("%d line%s with garbled accents" % (s["moji_lines"], "" if s["moji_lines"] == 1 else "s"))
    return p


def repair(path, name_for, note=None):
    b = read_all(path, 512 << 20)
    import os
    ext = os.path.splitext(path)[1] or ".txt"
    out = name_for(ext if len(ext) <= 6 else ".txt")
    s = analyse(b)
    if s["foreign"]:
        if not s["zeros"]:
            raise Plain("it is written in an older alphabet format, and converting it blindly would garble it")
        write_atomic(out, b.replace(b"\x00", b""))
        return Outcome("partial", "Kept all the text that is left and took the empty gaps out.", None, [out], [LOST])
    fixed_lines = 0; moji = 0
    bom = b[:3] == b"\xef\xbb\xbf"
    if s["utf16"]:
        text = b.decode(s["utf16"], "replace").lstrip("﻿")
        zeros = text.count("\x00")
        text = text.replace("\x00", "")
        result = text
    else:
        zeros = b.count(b"\x00")
        body = b[3:] if bom else b
        body = body.replace(b"\x00", b"")
        lines = body.split(b"\n")
        out_lines = []
        for line in lines:
            try:
                t = line.decode("utf-8")
            except UnicodeDecodeError:
                t = _cp1252(line); fixed_lines += 1
            t2, ch = _unmoji(t)
            if ch:
                moji += 1; t = t2
            out_lines.append(t)
        result = "\n".join(out_lines)
    if not (zeros or fixed_lines or moji or s["utf16"]):
        raise Plain("nothing needed changing in this text")
    data = (b"\xef\xbb\xbf" if bom else b"") + result.encode("utf-8")
    write_atomic(out, data)
    bits = []
    if fixed_lines:
        bits.append("%d line%s converted from an older format" % (fixed_lines, "" if fixed_lines == 1 else "s"))
    if moji:
        bits.append("garbled accents put right on %d line%s" % (moji, "" if moji == 1 else "s"))
    if zeros:
        bits.append("the empty gaps taken out")
    if s["utf16"]:
        bits.append("saved in today's usual format")
    if s["zero_runs"] or zeros > 16:
        return Outcome("partial", "Kept all the text that is left: " + ", ".join(bits) + ".", None, [out], [LOST])
    return Outcome("repaired", "All text kept: " + ", ".join(bits) + ".", 1.0, [out])
