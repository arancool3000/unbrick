"""ZIP-based files: plain .zip, Office (docx/xlsx/pptx), OpenDocument (odt/ods/odp), EPUB.

Repair = read every entry we can find from its LOCAL header (works when the end of the file, and with it the
zip's index, is gone), keep the ones whose checksum is right, rescue the readable start of damaged XML parts
(closed off cleanly at the last complete paragraph / row / slide shape), patch the Office/ODF bookkeeping
files so they only mention parts that still exist, and write a brand-new zip. As a last resort the text is
extracted to a .txt file.
"""
import bz2, io, lzma, os, re, struct, time, zipfile, zlib
from xml.parsers import expat

from bf_common import Outcome, Plain, NeedsTool, Data, pct, human, write_atomic

LFH = b"PK\x03\x04"
CDH = b"PK\x01\x02"
EOCD = b"PK\x05\x06"
DDS = b"PK\x07\x08"
MAX_MEM_PART = 64 << 20          # XML parts bigger than this are copied, not edited
BOMB = 1 << 30                   # a part that unpacks to more than this and 200 times its size is a "zip bomb"
XML_EXT = (".xml", ".rels", ".vml")


# ---------------------------------------------------------------- reading damaged zips

class Entry(object):
    __slots__ = ("name", "raw_name", "flag", "method", "crc", "csize", "usize", "hdr", "start", "end", "mtime",
                 "status", "data", "got", "why", "extra_len")

    def __init__(self):
        self.status = "unknown"     # good | partial | bad | locked (password) | unsupported
        self.data = None            # decoded bytes (XML parts) or None
        self.got = 0                # bytes decoded
        self.why = ""
        self.end = None


def _zip64_sizes(extra, csize, usize):
    i = 0
    while i + 4 <= len(extra):
        tag, ln = struct.unpack_from("<HH", extra, i)
        if tag == 1:
            body = extra[i + 4:i + 4 + ln]; j = 0
            if usize == 0xFFFFFFFF and j + 8 <= len(body):
                usize = struct.unpack_from("<Q", body, j)[0]; j += 8
            if csize == 0xFFFFFFFF and j + 8 <= len(body):
                csize = struct.unpack_from("<Q", body, j)[0]; j += 8
            break
        i += 4 + ln
    return csize, usize


def _decode_name(raw, flag):
    if flag & 0x800:
        return raw.decode("utf-8", "replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp437", "replace")


def central_directory(mm):
    """Whatever survives of the zip's index: {local header offset: (crc, csize, usize, name)} and the count the
    index says the zip should have (None when the end record is gone)."""
    info = {}; expected = None
    p = mm.rfind(EOCD, max(0, len(mm) - 70000))
    if p >= 0 and p + 22 <= len(mm):
        expected = struct.unpack_from("<H", mm, p + 10)[0]
        if expected == 0xFFFF:
            expected = None
    p = mm.find(CDH)
    n = 0
    while p >= 0 and n < 2000000:
        if p + 46 > len(mm):
            break
        (_, _, _, flag, method, _, _, crc, csize, usize, nlen, xlen, clen, _, _, _, off) = struct.unpack_from(
            "<IHHHHHHIIIHHHHHII", mm, p)
        raw = mm[p + 46:p + 46 + nlen]
        extra = mm[p + 46 + nlen:p + 46 + nlen + xlen]
        if csize == 0xFFFFFFFF or usize == 0xFFFFFFFF or off == 0xFFFFFFFF:
            csize, usize = _zip64_sizes(extra, csize, usize)
            if off == 0xFFFFFFFF:
                # offset is the field after the sizes that were 0xFFFFFFFF
                i = 0
                while i + 4 <= len(extra):
                    tag, ln = struct.unpack_from("<HH", extra, i)
                    if tag == 1 and ln >= 8:
                        off = struct.unpack_from("<Q", extra, i + 4 + ln - 8)[0]
                        break
                    i += 4 + ln
        if 0 < nlen < 4096:
            info[off] = (crc, csize, usize, _decode_name(raw, flag), method, flag, nlen, xlen)
        n += 1
        p = mm.find(CDH, p + 46 + nlen)
    return info, expected


def _decompressor(method, mm, start):
    if method == 8:
        return zlib.decompressobj(-15), 0
    if method == 12:
        return bz2.BZ2Decompressor(), 0
    if method == 14:
        # 2 bytes version, 2 bytes property size, then LZMA1 properties
        if start + 4 > len(mm):
            raise ValueError
        psize = struct.unpack_from("<H", mm, start + 2)[0]
        props = mm[start + 4:start + 4 + psize]
        if len(props) < 5:
            raise ValueError
        d = props[0]; lc = d % 9; d //= 9; lp = d % 5; pb = d // 5
        dict_size = struct.unpack_from("<I", props, 1)[0]
        f = [{"id": lzma.FILTER_LZMA1, "dict_size": max(dict_size, 4096), "lc": lc, "lp": lp, "pb": pb}]
        return lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=f), 4 + psize
    return None, 0


def decode(mm, e, sink=None, keep=False):
    """Decompress one entry, checking its checksum. Sets e.status / e.got / e.end; returns the data if keep."""
    out = [] if keep else None
    crc = 0; got = 0
    known = e.csize if (e.csize or not (e.flag & 8)) else None   # size unknown when a data descriptor is used
    if e.flag & 1:
        e.status = "locked"
        if known is not None:
            e.end = e.start + known
            if e.end > len(mm):
                e.status = "partial"; e.why = "cut off"
        return None
    if e.method == 0:
        if known is None:
            # stored with a data descriptor: the descriptor (or the next header) marks the end
            q = mm.find(DDS, e.start)
            nxt = mm.find(LFH, e.start)
            cands = [x for x in (q, nxt) if x >= 0]
            stop = min(cands) if cands else len(mm)
            known = stop - e.start
        stop = min(len(mm), e.start + known)
        for i in range(e.start, stop, 1 << 20):
            b = mm[i:min(stop, i + (1 << 20))]
            crc = zlib.crc32(b, crc); got += len(b)
            if sink: sink(b)
            if keep: out.append(b)
        e.end = stop; e.got = got
        if got < known:
            e.status = "partial"; e.why = "cut off"
        elif e.usize and got != e.usize and not (e.flag & 8):
            e.status = "bad"; e.why = "wrong size"
        elif e.crc and (crc & 0xFFFFFFFF) != e.crc:
            e.status = "bad" if got == known else "partial"; e.why = "checksum wrong"
        else:
            e.status = "good"
            if e.flag & 8 and not e.crc:
                e.crc = crc & 0xFFFFFFFF
        return b"".join(out) if keep else None
    try:
        d, skip = _decompressor(e.method, mm, e.start)
    except (ValueError, lzma.LZMAError):
        e.status = "bad"; e.why = "damaged header"; return None
    if d is None:
        e.status = "unsupported"; e.why = "compression method %d" % e.method
        return None
    if keep and sink is None:          # kept in memory: never more than an XML part should hold
        most = MAX_MEM_PART
    else:
        most = None
    pos = e.start + skip
    limit = len(mm) if known is None else min(len(mm), e.start + known)
    eof = False; err = False
    while pos < limit:
        chunk = mm[pos:min(limit, pos + (1 << 16 if e.method == 8 else 1 << 12))]      # bzip2 and LZMA can expand far more
        snap = d.copy() if e.method == 8 else None
        try:
            b = d.decompress(chunk)
        except (zlib.error, OSError, EOFError, lzma.LZMAError):
            if snap is not None:
                # damage inside this piece: take what can still be read from it, in small steps
                d = snap
                for i in range(0, len(chunk), 64):
                    try:
                        b = d.decompress(chunk[i:i + 64])
                    except zlib.error:
                        break
                    if b:
                        crc = zlib.crc32(b, crc); got += len(b)
                        if sink: sink(b)
                        if keep: out.append(b)
            err = True; break
        pos += len(chunk)
        if b:
            crc = zlib.crc32(b, crc); got += len(b)
            if sink: sink(b)
            if keep: out.append(b)
        if getattr(d, "eof", False):
            eof = True
            pos -= len(d.unused_data)
            break
        if e.usize and got > e.usize + (1 << 20) and known is not None:
            err = True; break
        if (most and got > most) or (got > (BOMB if sink else 64 * BOMB) and got > 200 * (pos - e.start)):
            err = True; break
    if not eof and not err and e.method == 8:
        try:
            b = d.flush()
            if b:
                crc = zlib.crc32(b, crc); got += len(b)
                if sink: sink(b)
                if keep: out.append(b)
        except zlib.error:
            pass
    crc &= 0xFFFFFFFF
    e.got = got
    if eof or (e.method == 14 and known is not None and pos >= e.start + known):
        e.end = pos if known is None else max(pos, e.start + known)
        if known is None:
            e.end = pos
        if e.flag & 8 and not e.crc:
            # take the checksum from the data descriptor that follows
            q = e.end
            if mm[q:q + 4] == DDS:
                q += 4
            if q + 12 <= len(mm):
                e.crc, cs, us = struct.unpack_from("<III", mm, q)
                if not e.usize: e.usize = us
        if e.crc and crc != e.crc:
            e.status = "bad"; e.why = "checksum wrong"
        elif e.usize and got != e.usize:
            e.status = "bad"; e.why = "wrong size"
        else:
            e.status = "good"; e.crc = crc
    else:
        e.status = "partial"; e.why = "damaged" if err else "cut off"
    return b"".join(out) if keep else None


def scan(mm, keep_xml=True):
    """Every entry we can find, in file order. Uses local headers, so it works without the zip's index."""
    cd, expected = central_directory(mm)
    entries = []; seen = set()
    p = mm.find(LFH)
    while 0 <= p and p + 30 <= len(mm):
        (_, ver, flag, method, mt, md, crc, csize, usize, nlen, xlen) = struct.unpack_from("<IHHHHHIIIHH", mm, p)
        ok = 0 < nlen < 4096 and method in (0, 1, 6, 8, 9, 12, 14, 93, 95, 98, 99) and ver < 100
        if not ok:
            p = mm.find(LFH, p + 1); continue
        e = Entry()
        e.raw_name = bytes(mm[p + 30:p + 30 + nlen])
        e.name = _decode_name(e.raw_name, flag)
        extra = mm[p + 30 + nlen:p + 30 + nlen + xlen]
        csize, usize = _zip64_sizes(extra, csize, usize)
        e.flag, e.method, e.crc, e.csize, e.usize = flag, method, crc, csize, usize
        e.hdr = p; e.start = p + 30 + nlen + xlen; e.mtime = (md, mt)
        if p in cd:       # the index has the real sizes when the local header left them out
            ccrc, ccs, cus = cd[p][:3]
            if flag & 8 or not (e.csize or e.usize):
                e.crc, e.csize, e.usize = ccrc, ccs, cus
        if method == 99:
            e.flag |= 1           # AES-encrypted
        if e.name in seen:
            p = mm.find(LFH, p + 1); continue
        want = keep_xml and (e.name.lower().endswith(XML_EXT) or e.name in ("mimetype", "[Content_Types].xml")) \
            and (e.usize or 0) <= MAX_MEM_PART
        data = decode(mm, e, keep=want)
        if want and data is not None:
            e.data = data
        entries.append(e); seen.add(e.name)
        nxt = e.end if (e.end and e.status in ("good", "locked")) else e.start
        p = mm.find(LFH, max(nxt, p + 1))
    # entries whose own header was destroyed, but which the zip's index still describes
    for off in sorted(cd):
        crc, csize, usize, name, method, flag, nlen, xlen = cd[off]
        if name in seen or not csize or off >= len(mm):
            continue
        for x in (xlen, 0):
            e = Entry()
            e.name = name; e.raw_name = name.encode("utf-8"); e.flag = flag & ~8; e.method = method
            e.crc, e.csize, e.usize = crc, csize, usize
            e.hdr = off; e.start = off + 30 + nlen + x; e.mtime = None
            want = keep_xml and (name.lower().endswith(XML_EXT) or name in ("mimetype", "[Content_Types].xml")) \
                and usize <= MAX_MEM_PART
            data = decode(mm, e, keep=want)
            if e.status in ("good", "locked") or x == 0:
                if want and data is not None:
                    e.data = data
                break
        entries.append(e); seen.add(name)
    entries.sort(key=lambda e: e.hdr)
    return entries, expected


# ---------------------------------------------------------------- writing a fresh zip

def _dos_now():
    t = time.localtime()
    return ((t.tm_year - 1980) << 9 | t.tm_mon << 5 | t.tm_mday, t.tm_hour << 11 | t.tm_min << 5 | t.tm_sec // 2)


class Writer(object):
    """A minimal zip writer that can copy already-compressed data untouched (fast, keeps passwords intact)."""
    def __init__(self, f):
        self.f = f; self.cd = []; self.names = set()

    def _put(self, name, method, flag, crc, csize, usize, mtime, feed):
        raw = name.encode("utf-8")
        flag = (flag & ~0x8) | 0x800
        off = self.f.tell()
        z64 = csize >= 0xFFFFFFFF or usize >= 0xFFFFFFFF
        extra = struct.pack("<HHQQ", 1, 16, usize, csize) if z64 else b""
        md, mt = mtime or _dos_now()
        self.f.write(struct.pack("<IHHHHHIIIHH", 0x04034b50, 45 if z64 else 20, flag, method, mt, md, crc,
                                 0xFFFFFFFF if z64 else csize, 0xFFFFFFFF if z64 else usize, len(raw), len(extra)))
        self.f.write(raw); self.f.write(extra)
        feed()
        self.cd.append((raw, method, flag, crc, csize, usize, md, mt, off))
        self.names.add(name)

    def add_bytes(self, name, data, store=False, mtime=None):
        crc = zlib.crc32(data) & 0xFFFFFFFF
        if store:
            comp, method = data, 0
        else:
            c = zlib.compressobj(6, zlib.DEFLATED, -15)
            comp = c.compress(data) + c.flush(); method = 8
        self._put(name, method, 0, crc, len(comp), len(data), mtime, lambda: self.f.write(comp))

    def add_raw(self, src_mm, e):
        """Copy an entry's compressed bytes exactly as they were (they passed their checksum)."""
        size = e.end - e.start
        def feed():
            for i in range(e.start, e.end, 1 << 20):
                self.f.write(src_mm[i:min(e.end, i + (1 << 20))])
        self._put(e.name, e.method, e.flag & 0x7, e.crc, size, e.usize, e.mtime, feed)

    def add_partial(self, src_mm, e):
        """The readable start of a damaged file, written straight to disk (it can be a video of many GB)."""
        crc = [0, 0]
        def count(b): crc[0] = zlib.crc32(b, crc[0]); crc[1] += len(b)
        decode(src_mm, e, sink=count)
        if crc[1]:
            self._put(_partial_name(e.name), 0, 0, crc[0] & 0xFFFFFFFF, crc[1], crc[1], e.mtime, lambda: decode(src_mm, e, sink=self.f.write))

    def close(self):
        start = self.f.tell()
        for raw, method, flag, crc, csize, usize, md, mt, off in self.cd:
            z64 = csize >= 0xFFFFFFFF or usize >= 0xFFFFFFFF or off >= 0xFFFFFFFF
            extra = struct.pack("<HHQQQ", 1, 24, usize, csize, off) if z64 else b""
            self.f.write(struct.pack("<IHHHHHHIIIHHHHHII", 0x02014b50, 45 if z64 else 20, 45 if z64 else 20, flag,
                                     method, mt, md, crc, 0xFFFFFFFF if z64 else csize,
                                     0xFFFFFFFF if z64 else usize, len(raw), len(extra), 0, 0, 0, 0,
                                     0xFFFFFFFF if z64 else off))
            self.f.write(raw); self.f.write(extra)
        end = self.f.tell(); n = len(self.cd)
        if n >= 0xFFFF or end >= 0xFFFFFFFF or start >= 0xFFFFFFFF:
            self.f.write(struct.pack("<IQHHIIQQQQ", 0x06064b50, 44, 45, 45, 0, 0, n, n, end - start, start))
            self.f.write(struct.pack("<IIQI", 0x07064b50, 0, end, 1))
            self.f.write(struct.pack("<IHHHHIIH", 0x06054b50, 0, 0, 0xFFFF, 0xFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0))
        else:
            self.f.write(struct.pack("<IHHHHIIH", 0x06054b50, 0, 0, n, n, end - start, start, 0))


# ---------------------------------------------------------------- rescuing damaged XML

TOKEN = re.compile(r"<!--.*?-->|<\?.*?\?>|<!\[CDATA\[.*?\]\]>|<!DOCTYPE[^<>]*>|<(/?)([A-Za-z_][\w:.\-]*)((?:[^<>\"']|\"[^<\"]*\"|'[^<']*')*?)(/?)>",
                   re.S)


def wellformed(b):
    try:
        expat.ParserCreate(None, "}").Parse(b, True)      # checks it without building the whole document in memory
        return True
    except Exception:
        return False


def close_xml(data, safe=None):
    """The readable start of a cut-off or damaged XML part, closed off so it parses again.
    Cuts after the last complete element named in `safe` (e.g. a Word paragraph) and closes everything still
    open. Returns bytes, or None if nothing usable."""
    text = data.decode("utf-8", "replace")
    # stop at the first sign of garbage: the replacement char or control bytes
    bad = re.search(u"[�\x00-\x08\x0b\x0c\x0e-\x1f]", text)
    if bad:
        text = text[:bad.start()]
    for a, z in (("<!--", "-->"), ("<?", "?>"), ("<![CDATA[", "]]>")):      # never closed: nothing after it can be used
        j = text.find(a, text.rfind(z) + 1)
        if j >= 0:
            text = text[:j]
    stack = []; cuts = []        # (position after a safe close, copy of stack)
    for m in TOKEN.finditer(text):
        if m.group(2) is None:
            continue
        closing, name, selfclose = m.group(1), m.group(2), m.group(4)
        if selfclose:
            continue
        if closing:
            if stack and stack[-1] == name:
                stack.pop()
            elif name in stack:
                while stack and stack[-1] != name:
                    stack.pop()
                if stack: stack.pop()
            else:
                break        # mismatched: the rest is not trustworthy
            if safe is None or name in safe:
                cuts.append((m.end(), tuple(stack)))
        else:
            stack.append(name)
            if len(stack) > 1000:
                break        # no real document nests like this
    if not cuts:
        return None
    # try the latest cut first, then step back until it parses
    tries = 0; i = len(cuts) - 1
    while i >= 0 and tries < 40:
        pos, st = cuts[i]
        if not st:
            out = text[:pos]
        else:
            out = text[:pos] + "".join("</%s>" % n for n in reversed(st))
        b = out.encode("utf-8")
        if wellformed(b):
            return b
        tries += 1
        i -= max(1, (len(cuts) - i) // 2)
    return None


SAFE = {
    "word/": {"w:p", "w:tbl", "w:sdt"},
    "xl/worksheets/": {"row"},
    "xl/sharedStrings.xml": {"si"},
    "ppt/slides/": {"p:sp", "p:pic", "p:graphicFrame", "p:grpSp", "p:cxnSp"},
    "content.xml": {"text:p", "text:h", "table:table-row", "text:list", "table:table", "draw:frame"},
    "styles.xml": None,
}


def safe_for(name):
    for k, v in SAFE.items():
        if name.startswith(k) or name == k:
            return v
    return None


# ---------------------------------------------------------------- text as a last resort

def _unesc(s):
    return (s.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&apos;", "'")
            .replace("&amp;", "&"))


def text_of(kind, parts):
    """Plain text from whatever XML survived (needs no well-formed XML). parts: {name: bytes}."""
    out = []
    def dec(b):
        return b.decode("utf-8", "replace")
    if kind == "docx":
        for name in ["word/document.xml"] + sorted(n for n in parts if re.match(r"word/(header|footer|footnotes|endnotes)", n)):
            if name not in parts: continue
            x = dec(parts[name])
            for para in re.findall(r"<w:p[ >].*?(?:</w:p>|$)", x, re.S):
                para = re.sub(r"<w:tab/>", "\t", para); para = re.sub(r"<w:br/>", "\n", para)
                bits = re.findall(r"<w:t(?: [^>]*)?>([^<]*)|(\t)|(\n)", para)
                t = "".join(a or b or c for a, b, c in bits)
                out.append(_unesc(t))
    elif kind == "xlsx":
        ss = []
        if "xl/sharedStrings.xml" in parts:
            for si in re.findall(r"<si>(.*?)(?:</si>|$)", dec(parts["xl/sharedStrings.xml"]), re.S):
                ss.append(_unesc("".join(re.findall(r"<t(?: [^>]*)?>([^<]*)", si))))
        for name in sorted((n for n in parts if n.startswith("xl/worksheets/sheet")),
                           key=lambda n: int(re.sub(r"\D", "", n) or 0)):
            out.append("=== %s ===" % os.path.splitext(os.path.basename(name))[0])
            for row in re.findall(r"<row[ >].*?(?:</row>|$)", dec(parts[name]), re.S):
                cells = []
                for attrs, body in re.findall(r"<c([^>]*?)(?:/>|>(.*?)</c>)", row, re.S):
                    v = re.search(r"<v>([^<]*)</v>", body or "")
                    t = re.search(r'\bt="(\w+)"', attrs)
                    if t and t.group(1) == "s" and v:
                        i = int(v.group(1)) if v.group(1).isdigit() else -1
                        cells.append(ss[i] if 0 <= i < len(ss) else "")
                    elif t and t.group(1) == "inlineStr":
                        cells.append(_unesc("".join(re.findall(r"<t(?: [^>]*)?>([^<]*)", body or ""))))
                    else:
                        cells.append(_unesc(v.group(1)) if v else "")
                out.append("\t".join(cells))
    elif kind == "pptx":
        for name in sorted((n for n in parts if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                           key=lambda n: int(re.sub(r"\D", "", n))):
            out.append("=== %s ===" % os.path.splitext(os.path.basename(name))[0])
            for para in re.findall(r"<a:p>.*?(?:</a:p>|$)", dec(parts[name]), re.S):
                out.append(_unesc("".join(re.findall(r"<a:t>([^<]*)", para))))
    else:   # OpenDocument, EPUB, anything else
        names = ["content.xml"] if "content.xml" in parts else sorted(n for n in parts if n.endswith((".xhtml", ".html", ".xml")))
        for name in names:
            x = dec(parts[name])
            x = re.sub(r"<text:tab/>", "\t", x); x = re.sub(r"<text:line-break/>", "\n", x)
            for blk in re.findall(r"<(?:text:p|text:h|p|h\d)[ >](.*?)(?:</(?:text:p|text:h|p|h\d)>|$)", x, re.S):
                out.append(_unesc(re.sub(r"<[^>]+>", "", blk)))
    text = "\n".join(out).strip()
    return text


# ---------------------------------------------------------------- Office / ODF bookkeeping

CT_DEFAULTS = {"rels": "application/vnd.openxmlformats-package.relationships+xml", "xml": "application/xml",
               "png": "image/png", "jpeg": "image/jpeg", "jpg": "image/jpeg", "gif": "image/gif", "emf": "image/x-emf",
               "wmf": "image/x-wmf", "tif": "image/tiff", "tiff": "image/tiff", "bmp": "image/bmp", "svg": "image/svg+xml",
               "bin": "application/vnd.openxmlformats-officedocument.oleObject",
               "vml": "application/vnd.openxmlformats-officedocument.vmlDrawing"}
OX = "application/vnd.openxmlformats-officedocument."
CT_PARTS = [
    (r"word/document\.xml$", OX + "wordprocessingml.document.main+xml"),
    (r"word/styles\.xml$", OX + "wordprocessingml.styles+xml"),
    (r"word/settings\.xml$", OX + "wordprocessingml.settings+xml"),
    (r"word/webSettings\.xml$", OX + "wordprocessingml.webSettings+xml"),
    (r"word/fontTable\.xml$", OX + "wordprocessingml.fontTable+xml"),
    (r"word/numbering\.xml$", OX + "wordprocessingml.numbering+xml"),
    (r"word/footnotes\.xml$", OX + "wordprocessingml.footnotes+xml"),
    (r"word/endnotes\.xml$", OX + "wordprocessingml.endnotes+xml"),
    (r"word/comments\.xml$", OX + "wordprocessingml.comments+xml"),
    (r"word/header\d+\.xml$", OX + "wordprocessingml.header+xml"),
    (r"word/footer\d+\.xml$", OX + "wordprocessingml.footer+xml"),
    (r"xl/workbook\.xml$", OX + "spreadsheetml.sheet.main+xml"),
    (r"xl/worksheets/sheet\d+\.xml$", OX + "spreadsheetml.worksheet+xml"),
    (r"xl/sharedStrings\.xml$", OX + "spreadsheetml.sharedStrings+xml"),
    (r"xl/styles\.xml$", OX + "spreadsheetml.styles+xml"),
    (r"xl/theme/theme\d+\.xml$", OX + "theme+xml"),
    (r"word/theme/theme\d+\.xml$", OX + "theme+xml"),
    (r"ppt/theme/theme\d+\.xml$", OX + "theme+xml"),
    (r"ppt/presentation\.xml$", OX + "presentationml.presentation.main+xml"),
    (r"ppt/slides/slide\d+\.xml$", OX + "presentationml.slide+xml"),
    (r"ppt/slideLayouts/slideLayout\d+\.xml$", OX + "presentationml.slideLayout+xml"),
    (r"ppt/slideMasters/slideMaster\d+\.xml$", OX + "presentationml.slideMaster+xml"),
    (r"ppt/notesSlides/notesSlide\d+\.xml$", OX + "presentationml.notesSlide+xml"),
    (r"ppt/notesMasters/notesMaster\d+\.xml$", OX + "presentationml.notesMaster+xml"),
    (r"ppt/presProps\.xml$", OX + "presentationml.presProps+xml"),
    (r"ppt/viewProps\.xml$", OX + "presentationml.viewProps+xml"),
    (r"ppt/tableStyles\.xml$", OX + "presentationml.tableStyles+xml"),
    (r"docProps/core\.xml$", "application/vnd.openxmlformats-package.core-properties+xml"),
    (r"docProps/app\.xml$", OX + "extended-properties+xml"),
]
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
MAIN = {"docx": "word/document.xml", "xlsx": "xl/workbook.xml", "pptx": "ppt/presentation.xml"}


def content_types(names):
    exts = sorted(set(n.rsplit(".", 1)[-1].lower() for n in names if "." in n.rsplit("/", 1)[-1]))
    x = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
         '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">']
    for ext in exts:
        if ext in CT_DEFAULTS:
            x.append('<Default Extension="%s" ContentType="%s"/>' % (ext, CT_DEFAULTS[ext]))
    for n in sorted(names):
        for pat, ct in CT_PARTS:
            if re.match(pat, n):
                x.append('<Override PartName="/%s" ContentType="%s"/>' % (n, ct))
    x.append("</Types>")
    return "".join(x).encode("utf-8")


def _rels_path(part):
    d, b = os.path.split(part)
    return (d + "/" if d else "") + "_rels/" + b + ".rels"


def _resolve(base_part, target):
    if target.startswith("/"):
        return target[1:]
    d = os.path.dirname(base_part)
    parts = (d.split("/") if d else []) + target.split("/")
    out = []
    for p in parts:
        if p == "..":
            if out: out.pop()
        elif p and p != ".":
            out.append(p)
    return "/".join(out)


def prune_rels(rels_name, rels_xml, present):
    """Drop relationships that point at parts that no longer exist. Returns (new xml, lost target names)."""
    owner = rels_name.replace("_rels/", "")[:-5]
    lost = []
    def keep(m):
        tag = m.group(0)
        if 'TargetMode="External"' in tag:
            return tag
        t = re.search(r'Target="([^"]*)"', tag)
        if not t:
            return tag
        target = _resolve(owner, _unesc(t.group(1)))
        if target in present:
            return tag
        lost.append(target)
        return ""
    x = re.sub(r"<Relationship\b[^>]*/>", keep, rels_xml.decode("utf-8", "replace"))
    return x.encode("utf-8"), lost


def rel_ids(rels_xml):
    return set(re.findall(r'<Relationship\b[^>]*\bId="([^"]*)"', rels_xml.decode("utf-8", "replace")))


def drop_refs(xml, ids):
    """Remove pictures/links/headers whose relationship is gone, so Office doesn't refuse the document."""
    if not ids:
        return xml
    x = xml.decode("utf-8", "replace")
    alt = "|".join(re.escape(i) for i in ids)
    ref = r'r:(?:embed|id|link|pict)="(?:%s)"' % alt
    # whole drawings / pictures that point at a lost relationship
    for tag in ("w:drawing", "w:pict", "w:object", "p:pic", "mc:AlternateContent"):
        x = re.sub(r"<%s\b(?:(?!</%s>).)*?%s.*?</%s>" % (tag, tag, ref, tag), "", x, flags=re.S)
    # self-closing references (headers, footers, sheets)
    x = re.sub(r"<[\w:]+\b[^>]*%s[^>]*/>" % ref, "", x)
    # links: keep the text, drop the link
    x = re.sub(r'\s' + ref, "", x)
    return x.encode("utf-8")


def default_rels(kind, present):
    main = MAIN.get(kind)
    x = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
         '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">']
    if main and main in present:
        x.append('<Relationship Id="rId1" Type="%s/officeDocument" Target="%s"/>' % (REL, main))
    if "docProps/core.xml" in present:
        x.append('<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/'
                 'metadata/core-properties" Target="docProps/core.xml"/>')
    if "docProps/app.xml" in present:
        x.append('<Relationship Id="rId3" Type="%s/extended-properties" Target="docProps/app.xml"/>' % REL)
    x.append("</Relationships>")
    return "".join(x).encode("utf-8")


MAIN_RELS = {  # part-name pattern -> relationship type, for a main-part .rels we have to rebuild
    r"word/styles\.xml$": "styles", r"word/settings\.xml$": "settings", r"word/webSettings\.xml$": "webSettings",
    r"word/fontTable\.xml$": "fontTable", r"word/numbering\.xml$": "numbering", r"word/theme/theme1\.xml$": "theme",
    r"word/footnotes\.xml$": "footnotes", r"word/endnotes\.xml$": "endnotes",
    r"xl/worksheets/sheet\d+\.xml$": "worksheet", r"xl/sharedStrings\.xml$": "sharedStrings",
    r"xl/styles\.xml$": "styles", r"xl/theme/theme1\.xml$": "theme",
    r"ppt/slides/slide\d+\.xml$": "slide", r"ppt/slideMasters/slideMaster\d+\.xml$": "slideMaster",
    r"ppt/theme/theme1\.xml$": "theme", r"ppt/presProps\.xml$": "presProps", r"ppt/viewProps\.xml$": "viewProps",
}


def rebuild_main_rels(kind, present):
    main = MAIN[kind]; d = os.path.dirname(main)
    x = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
         '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">']
    n = 0; ids = {}
    for name in sorted(present, key=lambda s: (len(s), s)):
        for pat, typ in MAIN_RELS.items():
            if re.match(pat, name):
                n += 1; ids[name] = "rId%d" % n
                x.append('<Relationship Id="rId%d" Type="%s/%s" Target="%s"/>' % (n, REL, typ, name[len(d) + 1:]))
    x.append("</Relationships>")
    return "".join(x).encode("utf-8"), ids


def new_workbook(sheets_rids):
    x = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
         '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="%s"><sheets>' % REL]
    for i, (name, rid) in enumerate(sheets_rids, 1):
        x.append('<sheet name="%s" sheetId="%d" r:id="%s"/>' % (name, i, rid))
    x.append("</sheets></workbook>")
    return "".join(x).encode("utf-8")


def new_presentation(slide_rids, master_rid):
    x = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
         '<p:presentation xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="%s" '
         'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">' % REL]
    if master_rid:
        x.append('<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="%s"/></p:sldMasterIdLst>' % master_rid)
    x.append("<p:sldIdLst>")
    for i, rid in enumerate(slide_rids):
        x.append('<p:sldId id="%d" r:id="%s"/>' % (256 + i, rid))
    x.append('</p:sldIdLst><p:sldSz cx="12192000" cy="6858000"/><p:notesSz cx="6858000" cy="9144000"/></p:presentation>')
    return "".join(x).encode("utf-8")


def odf_manifest(names, mimetype):
    x = ['<?xml version="1.0" encoding="UTF-8"?>',
         '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.2">',
         '<manifest:file-entry manifest:full-path="/" manifest:media-type="%s"/>' % mimetype]
    for n in sorted(names):
        if n in ("mimetype",) or n.startswith("META-INF/"):
            continue
        mt = "text/xml" if n.endswith(".xml") else ("image/png" if n.endswith(".png") else
                                                       "image/jpeg" if n.endswith((".jpg", ".jpeg")) else "")
        x.append('<manifest:file-entry manifest:full-path="%s" manifest:media-type="%s"/>' % (n, mt))
    x.append("</manifest:manifest>")
    return "".join(x).encode("utf-8")


# ---------------------------------------------------------------- the family

def family(names, mimetype=None):
    s = set(names)
    if mimetype and mimetype.startswith(b"application/vnd.oasis.opendocument"):
        return "odf"
    if mimetype and mimetype.startswith(b"application/epub+zip"):
        return "epub"
    # a plain zip can hold a folder called "word" too: Office files also have their own bookkeeping parts
    for d, fam in (("word/", "docx"), ("xl/", "xlsx"), ("ppt/", "pptx")):
        if any(n.startswith(d) for n in s) and ("[Content_Types].xml" in s or "_rels/.rels" in s or MAIN[fam] in s
                                                or any(n.startswith(d + "_rels/") for n in s)):
            return fam
    if "content.xml" in s or "META-INF/manifest.xml" in s: return "odf"
    return "zip"


def sniff_family(head):
    """Office vs ODF vs plain zip from the first bytes (names of the first entries)."""
    names = re.findall(rb"PK\x03\x04.{26}", head[:65536], re.S)
    found = []
    p = head.find(LFH)
    while 0 <= p < len(head) - 30 and len(found) < 40:
        nlen = struct.unpack_from("<H", head, p + 26)[0]
        found.append(head[p + 30:p + 30 + nlen].decode("utf-8", "replace"))
        p = head.find(LFH, p + 30)
    mt = None
    if head[30:38] == b"mimetype":
        mt = head[38:38 + 80]
    return family(found, mt), mt


def check(path):
    """Quick health check. Returns a list of problems (empty = looks fine)."""
    problems = []
    try:
        with zipfile.ZipFile(path) as z:
            total = sum(i.file_size for i in z.infolist())
            if total > BOMB and total > 200 * os.path.getsize(path):
                raise NeedsTool("it would unpack to %s, far more than its own size, which is how a trap file (a \"zip "
                                "bomb\") looks" % human(total))
            bad = z.testzip()
            if bad:
                problems.append("a part inside is damaged (%s)" % bad)
            names = z.namelist()
            fam = family(names)
            main = MAIN.get(fam)
            if main and main not in names and "_rels/.rels" in names:
                # some programs give the main part another name (document2.xml, workbook.bin): the package says which
                m = re.search(rb'<Relationship\b[^>]*/officeDocument"[^>]*>', z.read("_rels/.rels"))
                t = re.search(rb'Target="/?([^"]*)"', m.group(0)) if m else None
                if t and t.group(1).decode("utf-8", "replace") in names:
                    main = t.group(1).decode("utf-8", "replace")
            if main and main not in names:
                problems.append("the main part of the document is missing")
            elif main and main.endswith(".xml") and z.getinfo(main).file_size <= 4 * MAX_MEM_PART:
                if not wellformed(z.read(main)):
                    problems.append("the main part of the document is damaged")
    except zipfile.BadZipFile:
        problems.append("the file's index (end of the zip) is missing or damaged")
    except (NotImplementedError, RuntimeError):
        pass       # password-protected or an unusual compression method: not damage
    except (OSError, EOFError, zlib.error, ValueError, struct.error):
        problems.append("parts of the file cannot be read")
    return problems


def repair(path, name_for, kind_hint=None):
    """name_for(ext) gives a free output path next to the original. Returns an Outcome."""
    with Data(path) as d:
        mm = d.mm
        entries, expected = scan(mm)
        if not entries:
            return Outcome("failed", "No readable parts were found inside this file. It may be too badly damaged; "
                                     "try Deep Recovery to look for an earlier copy.")
        names = [e.name for e in entries]
        mt = None
        for e in entries:
            if e.name == "mimetype" and e.data:
                mt = e.data.strip()
        fam = family(names, mt)
        if fam == "zip" and kind_hint in ("docx", "xlsx", "pptx", "odf", "epub"):
            fam = kind_hint
        good = [e for e in entries if e.status in ("good", "locked")]
        partial = [e for e in entries if e.status == "partial"]
        bad = [e for e in entries if e.status in ("bad", "unsupported")]
        notes = []
        parts = {}            # name -> bytes we will write (edited / rescued)
        raw = {}              # name -> Entry copied untouched
        rescued = []
        for e in entries:
            if e.status in ("good", "locked"):
                if e.data is not None and fam != "zip":
                    parts[e.name] = e.data
                else:
                    raw[e.name] = e
            elif e.status in ("partial", "bad") and e.name.lower().endswith(XML_EXT) and fam != "zip":
                # decode as far as it goes, then close off cleanly
                data = e.data if e.data is not None else decode(mm, e, keep=True)
                if data:
                    fixed = close_xml(data, safe_for(e.name))
                    if fixed:
                        parts[e.name] = fixed; rescued.append((e, min(len(fixed), len(data))))      # what was kept
        all_text_parts = dict(parts)
        for e in partial + bad:
            if e.name not in all_text_parts and e.name.lower().endswith(XML_EXT):
                data = e.data if e.data is not None else decode(mm, e, keep=True)
                if data:
                    all_text_parts[e.name] = data

        ext = {"docx": ".docx", "xlsx": ".xlsx", "pptx": ".pptx", "zip": ".zip", "epub": ".epub"}.get(fam)
        if fam == "odf":
            ext = os.path.splitext(path)[1].lower() or ".odt"
            if ext not in (".odt", ".ods", ".odp", ".odg", ".ott", ".ots", ".otp"):
                ext = {b"text": ".odt", b"spre": ".ods", b"pres": ".odp", b"grap": ".odg"}.get(
                    (mt or b"")[len("application/vnd.oasis.opendocument."):][:4], ".odt")
        if fam == "zip":
            ext = os.path.splitext(path)[1].lower()
            if ext in ("", ".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp"):
                ext = ".zip"

        present = set(parts) | set(raw)
        lost_refs = []
        if fam in MAIN:
            _office_fixups(fam, parts, raw, present, notes, lost_refs)
        elif fam == "odf":
            if "mimetype" not in present and mt:
                parts["mimetype"] = mt
            if "META-INF/manifest.xml" not in present or "META-INF/manifest.xml" in [e.name for e, _ in rescued]:
                parts["META-INF/manifest.xml"] = odf_manifest(present | set(parts), (mt or b"application/vnd.oasis.opendocument.text").decode("ascii", "replace"))
            else:
                # drop manifest lines for parts that are gone
                x = parts["META-INF/manifest.xml"].decode("utf-8", "replace")
                def k(m):
                    p = m.group(1)
                    if p == "/" or p.endswith("/") or p in present:
                        return m.group(0)
                    lost_refs.append(p); return ""
                parts["META-INF/manifest.xml"] = re.sub(r'<manifest:file-entry[^>]*manifest:full-path="([^"]*)"[^>]*/>', k, x).encode("utf-8")

        out = name_for(ext)
        order = [e.name for e in entries] + sorted(n for n in parts if n not in names)
        if fam == "odf" and "mimetype" in order:
            order.remove("mimetype"); order.insert(0, "mimetype")
        if fam in MAIN and "[Content_Types].xml" in order:
            order.remove("[Content_Types].xml"); order.insert(0, "[Content_Types].xml")
        emap = dict((e.name, e) for e in entries)

        def writer(f):
            w = Writer(f)
            for n in order:
                if n in w.names:
                    continue
                if n in parts:
                    w.add_bytes(n, parts[n], store=(n == "mimetype"), mtime=emap[n].mtime if n in emap else None)
                elif n in raw:
                    w.add_raw(mm, raw[n])
            if fam == "zip":
                # damaged files inside a plain zip: keep the readable start, clearly named
                for e in partial:
                    w.add_partial(mm, e)
            w.close()
        write_atomic(out, writer)

        # did we make something that opens?
        problems = check(out)
        main = MAIN.get(fam) or ("content.xml" if fam == "odf" else None)
        main_ok = main is None or (main in parts and wellformed(parts[main]))
        outputs = [out]
        total = len(entries)
        n_ok = len(good)
        lost_tail = expected is None or (expected and expected > total)
        missing = (expected - total) if (expected and expected > total) else None
        bits = []
        if fam == "zip":
            files = [e for e in entries if not e.name.endswith("/")]
            okf = [e for e in files if e.status in ("good", "locked")]
            if expected is None:
                msg = "Saved all %d intact file%s that were still in it" % (len(okf), "" if len(okf) == 1 else "s")
            else:
                msg = "Saved %d of %d files intact" % (len(okf), len(files) + (missing or 0))
            if partial:
                msg += ", plus the readable start of %d damaged file%s (named \"... (partial)\")" % (
                    len(partial), "" if len(partial) == 1 else "s")
            if expected is None:
                msg += ". The zip's own list of files (at its end) was missing, so any files stored after the damage are gone"
            saved = len(okf) / float(max(1, len(files) + (missing or 0)))
            st = "repaired" if saved >= 0.999 and not partial and expected is not None else (
                "partial" if okf or partial else "failed")
            if expected is None:
                saved = None
            return Outcome(st, msg + ".", saved, outputs)

        # documents
        main_frac = 1.0; kept = dict((e.name, n) for e, n in rescued)
        for e, got in rescued:
            if e.name == main or (fam == "odf" and e.name == "content.xml"):
                main_frac = got / float(e.usize) if e.usize else None
        pages = {"xlsx": "xl/worksheets/sheet", "pptx": "ppt/slides/slide"}.get(fam)
        page_es = [e for e in entries if pages and e.name.startswith(pages)]
        if page_es:
            tot = sum(e.usize or e.got for e in page_es)
            gotb = sum((e.usize or e.got) if e.status == "good" else kept.get(e.name, 0) for e in page_es)
            main_frac = gotb / float(tot) if tot else main_frac
        if not main_ok:
            text = text_of(fam, all_text_parts)
            if text:
                tout = name_for(".txt")
                write_atomic(tout, (text + "\n").encode("utf-8"))
                outputs = [tout]
                _quiet_remove_own(out)      # the half-rebuilt document would not open: keep only the text
                return Outcome("partial", "The document's structure could not be rebuilt, but its text was saved "
                                          "(%d characters) to a plain-text file." % len(text), None, outputs,
                               notes + ["formatting, pictures and layout are lost in the text copy"])
            _quiet_remove_own(out)
            return Outcome("failed", "The main part of the document is missing or unreadable, and no text could be "
                                     "rescued. Try Deep Recovery to look for an earlier copy or an autosave.")
        dropped = [e.name for e in bad + partial if e.name not in parts]
        if main_frac is not None and main_frac < 0.999:
            bits.append("about %s of the main %s" % (pct(main_frac), {"docx": "text", "xlsx": "sheet data",
                                                                     "pptx": "slides", "odf": "content"}.get(fam, "content")))
        elif pages and any(n.startswith(pages) for n in dropped + lost_refs):
            bits.append("every %s that could be read" % ("sheet" if fam == "xlsx" else "slide"))
        else:
            bits.append("all of the main %s" % {"docx": "text", "xlsx": "sheet data", "pptx": "presentation",
                                                "odf": "content", "epub": "book"}.get(fam, "content"))
        if dropped or lost_refs:
            lost = sorted(set(dropped + lost_refs))
            bits.append("%d damaged or missing part%s left out (%s)" % (
                len(lost), "" if len(lost) == 1 else "s", _describe(lost)))
        # with the index gone, only the document's own list of parts can tell whether the end of it is missing
        sure = not lost_tail or fam in MAIN or (fam == "odf" and any(e.name == "META-INF/manifest.xml" for e in good))
        if rescued and main_frac is not None and main_frac >= 0.999:
            notes.append("a few words or values may be wrong where the damage was")
        if not sure:
            notes.append("the end of the file was missing; anything stored there (often settings, document "
                         "properties or the last pictures) is gone")
        # also keep the plain text whenever the text itself was cut
        if main_frac is not None and main_frac < 0.999 or problems:
            text = text_of(fam, all_text_parts)
            if text:
                tout = name_for(".txt")
                write_atomic(tout, (text + "\n").encode("utf-8"))
                outputs.append(tout)
                notes.append("a plain-text copy of everything readable was saved too")
        if problems:
            notes.append("still wrong with it: " + "; ".join(problems))
        whole = main_frac is not None and main_frac >= 0.999 and not dropped and not lost_refs and not problems and not rescued and sure
        st = "repaired" if whole else "partial"
        return Outcome(st, "Rebuilt the document: " + ", ".join(bits) + ".",
                       main_frac if main_frac is not None else None, outputs, notes)


def _quiet_remove_own(p):
    """Remove one of OUR OWN half-made outputs (never the user's file)."""
    try:
        os.remove(p)
    except OSError:
        pass


def _partial_name(n):
    b, e = os.path.splitext(n)
    return "%s (partial)%s" % (b, e)


def _describe(names):
    kinds = []
    for n in names:
        b = n.rsplit("/", 1)[-1]
        if "/media/" in n or n.startswith("Pictures/"): kinds.append("picture")
        elif "styles" in b: kinds.append("styles")
        elif "theme" in b: kinds.append("theme")
        elif "docProps" in n or b in ("meta.xml",): kinds.append("document properties")
        elif "settings" in b.lower() or "Props" in b: kinds.append("settings")
        elif b.startswith("sheet"): kinds.append("sheet")
        elif b.startswith("slide") and "Layout" not in b and "Master" not in b: kinds.append("slide")
        elif "font" in b.lower(): kinds.append("font list")
        elif b.startswith(("header", "footer")): kinds.append("header/footer")
        else: kinds.append(b)
    out = []
    for k in sorted(set(kinds), key=kinds.index):
        c = kinds.count(k)
        out.append("%d %ss" % (c, k) if c > 1 and not k.endswith("s") else k)
    return ", ".join(out[:6]) + (", ..." if len(out) > 6 else "")


def _office_fixups(fam, parts, raw, present, notes, lost_refs):
    main = MAIN[fam]
    # 1. main document's own relationship list
    mrels = _rels_path(main)
    if main in present and mrels not in present:
        x, ids = rebuild_main_rels(fam, present)
        parts[mrels] = x; present.add(mrels)
        if fam == "xlsx" and main in parts:
            # point the workbook's sheets at the rebuilt ids
            sheets = sorted((n for n in ids if n.startswith("xl/worksheets/")), key=lambda n: int(re.sub(r"\D", "", n)))
            parts[main] = new_workbook([("Sheet%d" % (i + 1), ids[n]) for i, n in enumerate(sheets)])
    # 2. missing main part we can make up from what's left
    if fam == "xlsx" and main not in present:
        sheets = sorted((n for n in present if re.match(r"xl/worksheets/sheet\d+\.xml$", n)), key=lambda n: int(re.sub(r"\D", "", n)))
        if sheets:
            rx, ids = rebuild_main_rels(fam, present)
            parts[mrels] = rx
            parts[main] = new_workbook([("Sheet%d" % (i + 1), ids[n]) for i, n in enumerate(sheets)])
            present.update([main, mrels]); notes.append("rebuilt the workbook from the sheets that survived")
    if fam == "pptx" and main not in present:
        slides = sorted((n for n in present if re.match(r"ppt/slides/slide\d+\.xml$", n)), key=lambda n: int(re.sub(r"\D", "", n)))
        if slides:
            rx, ids = rebuild_main_rels(fam, present)
            parts[mrels] = rx
            master = next((ids[n] for n in ids if "slideMaster" in n), None)
            parts[main] = new_presentation([ids[n] for n in slides], master)
            present.update([main, mrels]); notes.append("rebuilt the presentation from the slides that survived")
    if fam == "pptx" and main in present:
        _pptx_layouts(parts, present, notes)
    # 3. every .rels: drop links to lost parts; then in every part drop references to links that don't exist
    for rn in sorted(n for n in list(present) if n.endswith(".rels")):
        if rn in parts:
            new, lost = prune_rels(rn, parts[rn], present)
            if lost:
                parts[rn] = new
                lost_refs.extend(lost)
    for pn in [n for n in parts if not n.endswith(".rels") and n.lower().endswith(XML_EXT)]:
        x = parts[pn]
        refs = set(re.findall(rb'r:(?:embed|id|link|pict)="([^"]+)"', x))
        if not refs:
            continue
        rn = _rels_path(pn)
        if rn in raw and rn not in parts:
            continue          # too big to have been loaded; leave as it was
        defined = rel_ids(parts[rn]) if rn in parts else set()
        missing = set(r.decode("utf-8", "replace") for r in refs) - defined
        if missing:
            x = drop_refs(x, missing)
            x = re.sub(rb"<(p:\w+IdLst)>\s*</\1>", b"", x)
            parts[pn] = x
    # 4. top-level relationships
    if "_rels/.rels" not in present:
        parts["_rels/.rels"] = default_rels(fam, present); present.add("_rels/.rels")
    # 5. spreadsheet details that make Excel refuse a file
    if fam == "xlsx":
        ss = parts.get("xl/sharedStrings.xml")
        nss = len(re.findall(rb"<si[ >]", ss)) if ss else 0
        if not ss and any(re.search(rb'\bt="s"', parts[n]) for n in parts if n.startswith("xl/worksheets/sheet")):
            notes.append("the words typed into cells were stored in a part that was lost; numbers were kept")
        if ss:
            parts["xl/sharedStrings.xml"] = re.sub(rb'(count|uniqueCount)="\d+"', lambda m: m.group(1) + b'="%d"' % nss, ss)
        for n in [n for n in parts if n.startswith("xl/worksheets/sheet")]:
            x = parts[n]
            def fixcell(m):
                attrs, body = m.group(1), m.group(2) or b""
                if re.search(rb'\bt="s"', attrs):
                    v = re.search(rb"<v>(\d+)</v>", body)
                    if not v or int(v.group(1)) >= nss:
                        return b"<c" + re.sub(rb'\s*t="s"', b"", attrs) + b"/>"
                return m.group(0)
            x = re.sub(rb"<c\b([^>]*?)(?:/>|>(.*?)</c>)", fixcell, x, flags=re.S)
            if "xl/styles.xml" not in present:
                x = re.sub(rb'(<c\b[^>]*?)\s+s="\d+"', rb"\1", x)
            parts[n] = x
    # 6. content types: always regenerate from what we really have (it is a small list)
    if True:
        parts["[Content_Types].xml"] = content_types(present | set(parts))
        present.add("[Content_Types].xml")


# ---------------------------------------------------------------- PowerPoint: slides need a layout and a master

THEME = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="Rebuilt">'
         '<a:themeElements><a:clrScheme name="Rebuilt"><a:dk1><a:sysClr val="windowText" lastClr="000000"/></a:dk1><a:lt1><a:sysClr val="window" lastClr="FFFFFF"/></a:lt1>'
         '<a:dk2><a:srgbClr val="44546A"/></a:dk2><a:lt2><a:srgbClr val="E7E6E6"/></a:lt2><a:accent1><a:srgbClr val="4472C4"/></a:accent1><a:accent2><a:srgbClr val="ED7D31"/></a:accent2>'
         '<a:accent3><a:srgbClr val="A5A5A5"/></a:accent3><a:accent4><a:srgbClr val="FFC000"/></a:accent4><a:accent5><a:srgbClr val="5B9BD5"/></a:accent5><a:accent6><a:srgbClr val="70AD47"/></a:accent6>'
         '<a:hlink><a:srgbClr val="0563C1"/></a:hlink><a:folHlink><a:srgbClr val="954F72"/></a:folHlink></a:clrScheme>'
         '<a:fontScheme name="Rebuilt"><a:majorFont><a:latin typeface="Calibri Light"/><a:ea typeface=""/><a:cs typeface=""/></a:majorFont><a:minorFont><a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/></a:minorFont></a:fontScheme>'
         '<a:fmtScheme name="Rebuilt"><a:fillStyleLst>' + '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>' * 3 + '</a:fillStyleLst>'
         '<a:lnStyleLst>' + '<a:ln w="6350"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln>' * 3 + '</a:lnStyleLst>'
         '<a:effectStyleLst>' + '<a:effectStyle><a:effectLst/></a:effectStyle>' * 3 + '</a:effectStyleLst>'
         '<a:bgFillStyleLst>' + '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>' * 3 + '</a:bgFillStyleLst></a:fmtScheme></a:themeElements></a:theme>')
PNS = ('xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
       'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"')
TREE = ('<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/></p:spTree></p:cSld>')
MASTER = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<p:sldMaster %s>%s<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" '
          'accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" '
          'folHlink="folHlink"/><p:sldLayoutIdLst><p:sldLayoutId id="2147483901" r:id="rId1"/></p:sldLayoutIdLst></p:sldMaster>' % (PNS, TREE))
LAYOUT = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<p:sldLayout %s type="blank">%s<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>' % (PNS, TREE)
RELS_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'


def _rels_targets(parts, rels_name):
    if rels_name not in parts:
        return []
    owner = rels_name.replace("_rels/", "")[:-5]
    x = parts[rels_name].decode("utf-8", "replace")
    out = []
    for tag in re.findall(r"<Relationship\b[^>]*/>", x):
        t = re.search(r'Target="([^"]*)"', tag); ty = re.search(r'Type="([^"]*)"', tag)
        if t and ty and 'TargetMode="External"' not in tag:
            out.append((ty.group(1).rsplit("/", 1)[-1], _resolve(owner, _unesc(t.group(1)))))
    return out


def _add_rel(parts, rels_name, rid, typ, target):
    x = parts.get(rels_name, (RELS_HEAD + "</Relationships>").encode("utf-8")).decode("utf-8", "replace")
    x = x.replace("</Relationships>", '<Relationship Id="%s" Type="%s/%s" Target="%s"/></Relationships>' % (rid, REL, typ, target))
    parts[rels_name] = x.encode("utf-8")


def _pptx_layouts(parts, present, notes):
    slides = [n for n in present if re.match(r"ppt/slides/slide\d+\.xml$", n)]
    layouts = set(n for n in present if re.match(r"ppt/slideLayouts/slideLayout\d+\.xml$", n))
    masters = set(n for n in present if re.match(r"ppt/slideMasters/slideMaster\d+\.xml$", n))
    def has_master(layout):
        return any(t == "slideMaster" and tg in masters for t, tg in _rels_targets(parts, _rels_path(layout)))
    good_layouts = set(l for l in layouts if has_master(l))
    orphans = [s for s in slides if not any(t == "slideLayout" and tg in good_layouts
                                            for t, tg in _rels_targets(parts, _rels_path(s)))]
    if not orphans and masters:
        return
    m, l, th = "ppt/slideMasters/slideMaster901.xml", "ppt/slideLayouts/slideLayout901.xml", "ppt/theme/theme901.xml"
    parts[th] = THEME.encode("utf-8")
    parts[m] = MASTER.encode("utf-8")
    parts[l] = LAYOUT.encode("utf-8")
    _add_rel(parts, _rels_path(m), "rId1", "slideLayout", "../slideLayouts/slideLayout901.xml")
    _add_rel(parts, _rels_path(m), "rId2", "theme", "../theme/theme901.xml")
    _add_rel(parts, _rels_path(l), "rId1", "slideMaster", "../slideMasters/slideMaster901.xml")
    present.update([th, m, l, _rels_path(m), _rels_path(l)])
    _add_rel(parts, "ppt/_rels/presentation.xml.rels", "rId901", "slideMaster", "slideMasters/slideMaster901.xml")
    present.add("ppt/_rels/presentation.xml.rels")
    pres = parts["ppt/presentation.xml"].decode("utf-8", "replace")
    entry = '<p:sldMasterId id="2147483900" r:id="rId901"/>'
    if "<p:sldMasterIdLst>" in pres:
        pres = pres.replace("<p:sldMasterIdLst>", "<p:sldMasterIdLst>" + entry, 1)
    elif re.search(r"<p:sldMasterIdLst\s*/>", pres):
        pres = re.sub(r"<p:sldMasterIdLst\s*/>", "<p:sldMasterIdLst>%s</p:sldMasterIdLst>" % entry, pres, count=1)
    else:
        pres = re.sub(r"(<p:presentation\b[^>]*>)", r"\1<p:sldMasterIdLst>%s</p:sldMasterIdLst>" % entry, pres, count=1)
    parts["ppt/presentation.xml"] = pres.encode("utf-8")
    for s in orphans:
        rn = _rels_path(s)
        if rn in parts:
            x = parts[rn].decode("utf-8", "replace")
            x = re.sub(r'<Relationship\b[^>]*Type="[^"]*/slideLayout"[^>]*/>', "", x)
            parts[rn] = x.encode("utf-8")
        _add_rel(parts, rn, "rId901", "slideLayout", "../slideLayouts/slideLayout901.xml")
        present.add(rn)
    notes.append("%d slide%s had lost the design behind %s; a plain one was added" % (
        len(orphans), "" if len(orphans) == 1 else "s", "it" if len(orphans) == 1 else "them") if orphans else
        "the design behind the slides was lost; a plain one was added")
