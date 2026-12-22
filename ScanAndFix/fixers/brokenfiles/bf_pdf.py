"""PDF repair.

With qpdf on the stick (or the computer) qpdf rebuilds the file. Without it, a standard-library rebuild:
find every object in the file by its "N G obj" marker (the damaged index is ignored), unpack compressed
object streams, fix stream lengths, rescue the readable start of cut-off streams, rebuild the page list if
it was lost, and write a fresh cross-reference table.
"""
import os, random, re, zlib

from bf_common import Outcome, Plain, NeedsTool, find_tool, read_all, run, write_atomic, pct, inflate_salvage

WS = b" \t\r\n\f\x00"
OBJ = re.compile(rb"(?<![0-9])(\d{1,10})[ \t\r\n\f\x00]+(\d{1,5})[ \t\r\n\f\x00]+obj(?![A-Za-z])")
REF = re.compile(rb"(\d{1,10})\s+(\d{1,5})\s+R(?![A-Za-z])")
SPECIAL = re.compile(rb"<<|>>|[()<%\\]")
MAX_OBJ = 8388607             # the highest object number PDF allows
MAX_PART = 256 << 20          # one compressed part unpacking to more than this is a trap, not a page


def _skip_ws(d, i):
    n = len(d)
    while i < n:
        c = d[i:i + 1]
        if c in (b" ", b"\t", b"\r", b"\n", b"\f", b"\x00"):
            i += 1
        elif c == b"%":
            j = d.find(b"\n", i); k = d.find(b"\r", i)
            ends = [x for x in (j, k) if x >= 0]
            i = (min(ends) + 1) if ends else n
        else:
            break
    return i


def _dict_end(d, i, limit=8 << 20):
    """i points at '<<'. Returns the index just after the matching '>>', or -1."""
    depth = 0; n = min(len(d), i + limit)
    while i < n:
        m = SPECIAL.search(d, i, n)
        if not m:
            return -1
        t = m.group(0); i = m.start()
        if t == b"<<":
            depth += 1; i += 2
        elif t == b">>":
            depth -= 1; i += 2
            if depth == 0:
                return i
        elif t == b"(":
            lvl = 0
            while i < n:
                c = d[i:i + 1]
                if c == b"\\": i += 2; continue
                if c == b"(": lvl += 1
                elif c == b")":
                    lvl -= 1
                    if lvl == 0: i += 1; break
                i += 1
        elif t == b"<":
            j = d.find(b">", i + 1, n)
            if j < 0: return -1
            i = j + 1
        elif t == b"%":
            j = d.find(b"\n", i, n)
            i = n if j < 0 else j + 1
        else:
            i += 1
    return -1


def _int(dct, key):
    m = re.search(rb"/" + key + rb"(?![A-Za-z0-9])\s+(\d+)(?!\s+\d+\s+R)", dct)
    return int(m.group(1)) if m else None


class Obj(object):
    __slots__ = ("num", "gen", "pos", "body", "stream", "dct", "truncated", "from_objstm")

    def __init__(self, num, gen, pos):
        self.num, self.gen, self.pos = num, gen, pos
        self.body = b""; self.stream = None; self.dct = b""; self.truncated = False; self.from_objstm = False


def find_objects(d):
    objs = []
    covered = 0
    for m in OBJ.finditer(d):
        s = m.start()
        if s < covered or int(m.group(1)) > MAX_OBJ:
            continue
        o = Obj(int(m.group(1)), int(m.group(2)), s)
        i = _skip_ws(d, m.end())
        if d[i:i + 2] == b"<<":
            j = _dict_end(d, i)
            if j < 0:
                # dictionary cut off: the object is lost
                covered = m.end(); continue
            o.dct = d[i:j]
            k = _skip_ws(d, j)
            if d[k:k + 6] == b"stream":
                ds = k + 6
                if d[ds:ds + 2] == b"\r\n": ds += 2
                elif d[ds:ds + 1] in (b"\n", b"\r"): ds += 1
                L = _int(o.dct, b"Length")
                end = None
                if L is not None and ds + L <= len(d):
                    after = _skip_ws(d, ds + L)
                    if d[after:after + 9] == b"endstream":
                        end = ds + L; tail = after + 9
                if end is None:
                    e = d.find(b"endstream", ds)
                    nxt = OBJ.search(d, ds)
                    if e >= 0 and (nxt is None or e < nxt.start() or True):
                        end = e; tail = e + 9
                        if d[end - 2:end] == b"\r\n": end -= 2
                        elif d[end - 1:end] in (b"\n", b"\r"): end -= 1
                    else:
                        end = len(d) if nxt is None else nxt.start(); tail = end
                        o.truncated = True
                o.stream = d[ds:end]
                eo = d.find(b"endobj", tail, tail + 64)
                covered = eo + 6 if eo >= 0 else tail
            else:
                o.body = o.dct
                eo = d.find(b"endobj", j, j + 4096)
                covered = eo + 6 if eo >= 0 else j
        else:
            e = d.find(b"endobj", i)
            nxt = OBJ.search(d, m.end())
            if e < 0 or (nxt is not None and nxt.start() < e):
                stop = nxt.start() if nxt is not None else len(d)
                body = d[i:stop].strip()
                # a cut-off simple object is only trusted if it is short and complete-looking
                if not body or len(body) > 4096:
                    covered = m.end(); continue
                o.body = body; covered = stop
            else:
                o.body = d[i:e].strip(); covered = e + 6
        objs.append(o)
    return objs


def _filters(dct):
    m = re.search(rb"/Filter\s*(\[[^\]]*\]|/[A-Za-z0-9]+)", dct)
    return re.findall(rb"/([A-Za-z0-9]+)", m.group(1)) if m else []


def _inflate(data, partial_ok=False):
    try:
        z = zlib.decompressobj(); out = z.decompress(data, MAX_PART)
        if z.eof:
            return out
        if len(out) >= MAX_PART:
            raise Plain("a part inside unpacks to an enormous size, which is how a trap file looks, so it was left alone")
    except zlib.error:
        pass
    out, complete = inflate_salvage(data, limit=MAX_PART)
    if partial_ok:
        return out
    return out if complete else None


def unpack_objstm(o, partial=False):
    """The objects packed inside a compressed object stream (PDF 1.5+). With partial=True, a damaged stream
    still gives every object that lies completely before the damage."""
    if _filters(o.dct) not in ([b"FlateDecode"], [b"Fl"]):
        return None
    if re.search(rb"/DecodeParms", o.dct):
        return None
    raw = _inflate(o.stream, partial_ok=partial)
    if not raw:
        return None
    n = _int(o.dct, b"N"); first = _int(o.dct, b"First")
    if n is None or first is None or first > len(raw):
        return None
    nums = raw[:first].split()
    out = []
    pairs = []
    for k in range(n):
        try:
            pairs.append((int(nums[2 * k]), int(nums[2 * k + 1])))
        except (IndexError, ValueError):
            break
    if not pairs or (len(pairs) < n and not partial):
        return None
    for k, (num, off) in enumerate(pairs):
        start = first + off
        if k + 1 < len(pairs):
            end = first + pairs[k + 1][1]
            if end > len(raw):
                break
        else:
            end = len(raw)
            if partial:
                break        # the last object may be the one the damage cut through
        body = raw[start:end].strip()
        if body and (not partial or _looks_whole(body)):
            x = Obj(num, 0, o.pos + k); x.body = body; x.from_objstm = True
            out.append(x)
    return out


def _looks_whole(body):
    """Data unpacked just before a damaged spot can already be garbage: only trust complete, clean objects."""
    if sum(1 for c in body if c < 9 or 13 < c < 32 or c > 126) > len(body) // 50:
        return False
    if body.startswith(b"<<"):
        return _dict_end(body, 0) == len(body)
    if body.startswith(b"["):
        return body.endswith(b"]") and body.count(b"[") == body.count(b"]")
    return re.match(rb"^[-+0-9. ]+$|^/[A-Za-z0-9]+$|^\(.*\)$|^(true|false|null)$|^\d+ \d+ R$", body, re.S) is not None


def _fix_length(dct, n):
    if re.search(rb"/Length(?![A-Za-z0-9])", dct):
        return re.sub(rb"/Length(?![A-Za-z0-9])\s*\d+(?:\s+\d+\s+R)?", b"/Length %d" % n, dct, count=1)
    return dct[:-2] + b" /Length %d>>" % n


def _page_refs(objs_by_num, root):
    """Pages reachable from the catalog, in order; None if the tree is broken."""
    cat = objs_by_num.get(root)
    if cat is None:
        return None
    m = re.search(rb"/Pages\s+(\d+)\s+\d+\s+R", cat.body)
    if not m:
        return None
    out = []; seen = set()
    def walk(num, depth):
        if depth > 64 or num in seen:
            return False
        seen.add(num)
        o = objs_by_num.get(num)
        if o is None:
            return False
        if re.search(rb"/Type\s*/Pages(?![A-Za-z])", o.body):
            k = re.search(rb"/Kids\s*\[([^\]]*)\]", o.body)
            if not k:
                return False
            for r in REF.finditer(k.group(1)):
                if not walk(int(r.group(1)), depth + 1):
                    return False
            return True
        if re.search(rb"/Type\s*/Page(?![A-Za-z])", o.body):
            out.append(num); return True
        return False
    return out if walk(int(m.group(1)), 0) else None


def _pages_from_contents(objs, encrypted):
    """The page list was lost with everything describing the pages, but their drawing instructions survived:
    make a plain page around each one (standard fonts stand in for the lost ones)."""
    if encrypted:
        return []
    referenced = set()
    for o in objs.values():
        for r in REF.finditer(o.body if o.stream is None else o.dct):
            referenced.add(int(r.group(1)))
    made = []
    nxt = max(objs) + 1
    font = None
    for num in sorted(objs, key=lambda n: objs[n].pos):
        o = objs[num]
        if o.stream is None or num in referenced or re.search(rb"/Type|/Subtype|/Length1|/BitsPerComponent", o.dct):
            continue
        f = _filters(o.dct)
        raw = _inflate(o.stream, partial_ok=True) if f == [b"FlateDecode"] else (o.stream if not f else None)
        if not raw or not re.search(rb"\bBT\b|\bre\b|\bTj\b|\bDo\b", raw[:65536]):
            continue
        if font is None:
            font = nxt; nxt += 1
            fo = Obj(font, 0, 1 << 62); fo.body = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
            objs[font] = fo
        names = sorted(set(re.findall(rb"/([A-Za-z0-9_.+-]+)\s+[\d.]+\s+Tf", raw[:1 << 20])))
        fonts = b" ".join(b"/" + n + b" %d 0 R" % font for n in names)
        pg = Obj(nxt, 0, o.pos); nxt += 1
        pg.body = b"<< /Type /Page /MediaBox [0 0 612 792] /Contents %d 0 R /Resources << /Font << %s >> >> >>" % (num, fonts)
        objs[pg.num] = pg; made.append(pg)
    return made


def _trailer_info(d, objs):
    info = {}
    blobs = []
    for m in re.finditer(rb"trailer\s*<<", d):
        j = _dict_end(d, m.end() - 2)
        if j > 0:
            blobs.append(d[m.end() - 2:j])
    blobs += [o.dct for o in objs if re.search(rb"/Type\s*/XRef", o.dct)]
    for b in blobs:
        for key in (b"Root", b"Info", b"Encrypt"):
            r = re.search(rb"/" + key + rb"\s+(\d+)\s+(\d+)\s+R", b)
            if r:
                info[key] = (int(r.group(1)), int(r.group(2)))
        idm = re.search(rb"/ID\s*(\[[^\]]*\])", b)
        if idm:
            info[b"ID"] = idm.group(1)
    return info


def rebuild(d):
    """Returns (new pdf bytes, facts dict)."""
    found = find_objects(d)
    facts = {"objects": len(found), "truncated_streams": 0, "objstm_failed": 0, "pages_rebuilt": False}
    objs = {}
    for o in found:                     # later in the file = newer (incremental saves)
        if re.search(rb"/Type\s*/ObjStm", o.dct) and o.stream is not None:
            inner = unpack_objstm(o)
            if inner is None:
                inner = unpack_objstm(o, partial=True)
                facts["objstm_failed"] += 1
            for x in inner or []:
                objs[x.num] = x
            continue
        if re.search(rb"/Type\s*/XRef", o.dct):
            continue
        objs[o.num] = o
    info = _trailer_info(d, found)
    encrypted = b"Encrypt" in info
    if encrypted and facts["objstm_failed"]:
        raise Plain("this PDF is password-protected and stored in a way that needs qpdf to rebuild it "
                    "(qpdf is on the full stick under Tools/)")
    # streams: real lengths, and the readable start of cut-off compressed streams
    facts["damaged_streams"] = 0
    for o in objs.values():
        if o.stream is None:
            continue
        flate = _filters(o.dct) == [b"FlateDecode"] and not encrypted and not re.search(rb"/DecodeParms", o.dct)
        if o.truncated:
            facts["truncated_streams"] += 1
        if flate and (o.truncated or len(o.stream) < (64 << 20)):
            if o.truncated or _inflate(o.stream) is None:
                if not o.truncated:
                    facts["damaged_streams"] += 1
                raw = _inflate(o.stream, partial_ok=True)
                if raw:
                    o.stream = zlib.compress(raw)
        o.body = _fix_length(o.dct, len(o.stream)) + b"\nstream\n" + o.stream + b"\nendstream"
    # the catalog and its pages
    root = info.get(b"Root", (None,))[0]
    if root not in objs or not re.search(rb"/Type\s*/Catalog", objs[root].body):
        cats = [o.num for o in objs.values() if re.search(rb"/Type\s*/Catalog", o.body)]
        root = cats[-1] if cats else None
    all_pages = sorted((o for o in objs.values() if re.search(rb"/Type\s*/Page(?![A-Za-z])", o.body)),
                       key=lambda o: o.pos)
    expected = 0
    for o in objs.values():
        if re.search(rb"/Type\s*/Pages(?![A-Za-z])", o.body) and not re.search(rb"/Parent\s", o.body):
            c = _int(o.body, b"Count")
            if c: expected = max(expected, c)
    reach = _page_refs(objs, root) if root else None
    if reach is None or len(reach) < len(all_pages):
        # the page tree is broken: pages whose description was lost can still be rebuilt from their contents
        made = _pages_from_contents(objs, encrypted)
        if made:
            facts["pages_from_contents"] = len(made)
            def cpos(o):
                c = re.search(rb"/Contents\s+(\d+)\s+\d+\s+R", o.body)
                return objs[int(c.group(1))].pos if c and int(c.group(1)) in objs else o.pos
            all_pages = sorted(all_pages + made, key=cpos)
            reach = None
    if reach is None or len(reach) < len(all_pages):
        # rebuild the page list: one new "Pages" holding every page we found
        facts["pages_rebuilt"] = True
        new_pages = max(objs) + 1 if objs else 1
        order = [] if facts.get("pages_from_contents") else list(reach or [])
        in_order = set(order)            # a set: a list lookup here made big PDFs take hours
        for o in all_pages:
            if o.num not in in_order:
                order.append(o.num); in_order.add(o.num)
        inherit = b""
        for o in objs.values():
            if re.search(rb"/Type\s*/Pages(?![A-Za-z])", o.body):
                for key in (b"MediaBox", b"Resources", b"Rotate", b"CropBox"):
                    if key not in inherit:
                        m = re.search(rb"/" + key + rb"\s*(\[[^\]]*\]|\d+\s+\d+\s+R|\d+)", o.body)
                        if m:
                            inherit += b" /" + key + b" " + m.group(1)
        if b"MediaBox" not in inherit:
            inherit += b" /MediaBox [0 0 612 792]"
        p = Obj(new_pages, 0, len(d)); p.body = (b"<< /Type /Pages /Count %d /Kids [%s]%s >>" % (
            len(order), b" ".join(b"%d 0 R" % n for n in order), inherit))
        objs[new_pages] = p
        for n in order:
            o = objs[n]
            if re.search(rb"/Parent\s+\d+\s+\d+\s+R", o.body):
                o.body = re.sub(rb"/Parent\s+\d+\s+\d+\s+R", b"/Parent %d 0 R" % new_pages, o.body, count=1)
            else:
                o.body = o.body.replace(b"<<", b"<< /Parent %d 0 R" % new_pages, 1)
        if root and root in objs:
            c = objs[root]
            if re.search(rb"/Pages\s+\d+\s+\d+\s+R", c.body):
                c.body = re.sub(rb"/Pages\s+\d+\s+\d+\s+R", b"/Pages %d 0 R" % new_pages, c.body, count=1)
            else:
                c.body = c.body.replace(b"<<", b"<< /Pages %d 0 R" % new_pages, 1)
        else:
            root = new_pages + 1
            c = Obj(root, 0, len(d)); c.body = b"<< /Type /Catalog /Pages %d 0 R >>" % new_pages
            objs[root] = c
        reach = order
        for n in [n for n, o in objs.items() if n != new_pages and re.search(rb"/Type\s*/Pages(?![A-Za-z])", o.body)]:
            del objs[n]              # the old, broken page lists (copies in our memory only)
    if not reach:
        raise Plain("no pages could be found in this PDF")
    # references to objects that no longer exist (shown as blank or missing parts)
    missing = set()
    for o in objs.values():
        for r in REF.finditer(o.body if o.stream is None else o.dct):
            n = int(r.group(1))
            if n not in objs and n != 0:
                missing.add(n)
    facts.update(pages=len(reach), expected_pages=max(expected, len(reach)), missing_objects=len(missing),
                 encrypted=encrypted)
    # write
    ver = re.search(rb"%PDF-(\d\.\d)", d[:1024])
    out = [b"%PDF-" + (ver.group(1) if ver else b"1.7") + b"\n%\xe2\xe3\xcf\xd3\n"]
    pos = len(out[0]); offsets = {}
    for num in sorted(objs):
        o = objs[num]
        gen = o.gen if not o.from_objstm else 0
        chunk = b"%d %d obj\n" % (num, gen) + o.body + b"\nendobj\n"
        offsets[num] = (pos, gen)
        out.append(chunk); pos += len(chunk)
    size = max(objs) + 1
    xref = [b"xref\n0 1\n0000000000 65535 f \n"]
    nums = sorted(n for n in offsets if n)
    k = 0
    while k < len(nums):             # one section per unbroken run, so a stray huge number doesn't make a huge table
        e = k
        while e + 1 < len(nums) and nums[e + 1] == nums[e] + 1:
            e += 1
        xref.append(b"%d %d\n" % (nums[k], e - k + 1))
        xref += [b"%010d %05d n \n" % offsets[n] for n in nums[k:e + 1]]
        k = e + 1
    tr = b"trailer\n<< /Size %d /Root %d 0 R" % (size, root)
    if b"Info" in info and info[b"Info"][0] in objs:
        tr += b" /Info %d %d R" % info[b"Info"]
    if encrypted:
        tr += b" /Encrypt %d %d R" % info[b"Encrypt"]
    if b"ID" in info:
        tr += b" /ID " + info[b"ID"]
    tr += b" >>\nstartxref\n%d\n%%%%EOF\n" % pos
    out += xref; out.append(tr)
    return b"".join(out), facts


def check(path):
    try:
        d = read_all(path, 1 << 31)
    except Plain as e:
        return []
    problems = []
    if not d.startswith(b"%PDF-"):
        problems.append("the start of the file is damaged" if b"%PDF-" not in d[:1024] else "")
    if b"%%EOF" not in d[-2048:] and b"%%EOF" not in d.rstrip(b"\x00\r\n ")[-2048:]:
        problems.append("the end of the file is missing (it was cut off)")
    m = None
    for m in re.finditer(rb"startxref\s+(\d+)", d[-4096:]):
        pass
    if not m:
        problems.append("the index (cross-reference table) is missing")
    else:
        off = int(m.group(1))
        if d[off:off + 4] == b"xref":
            # spot-check entries
            sec = re.match(rb"xref\s+(\d+)\s+(\d+)\s*[\r\n]+", d[off:off + 64])
            if sec:
                start, count = int(sec.group(1)), int(sec.group(2))
                base = off + sec.end()
                idx = list(range(count)); random.Random(1).shuffle(idx)
                for k in idx[:60]:
                    e = d[base + 20 * k:base + 20 * k + 20]
                    mm = re.match(rb"(\d{10}) (\d{5}) ([nf])", e)
                    if not mm:
                        problems.append("the index is damaged"); break
                    if mm.group(3) == b"n":
                        o = int(mm.group(1))
                        h = OBJ.match(d, o)
                        if not h or int(h.group(1)) != start + k:
                            problems.append("the index points to the wrong places"); break
        elif not OBJ.match(d, off) or not re.search(rb"/Type\s*/XRef", d[off:off + 2048]):
            problems.append("the index points to the wrong place")
    if not problems and len(d) < (256 << 20):
        bad = 0
        found = find_objects(d)
        locked = b"Encrypt" in _trailer_info(d, found)       # password-protected: the parts are scrambled on purpose
        for o in [] if locked else found:
            if o.stream is not None and _filters(o.dct) == [b"FlateDecode"] and not re.search(rb"/DecodeParms", o.dct) \
                    and not re.search(rb"/Encrypt", d[-4096:]) and len(o.stream) < (64 << 20):
                try:
                    if _inflate(o.stream) is None:
                        bad += 1
                except Plain as e:
                    raise NeedsTool(str(e))
        if bad:
            problems.append("%d part%s inside (page contents, pictures or fonts) %s damaged" % (
                bad, "" if bad == 1 else "s", "is" if bad == 1 else "are"))
    tool = find_tool(["qpdf"])
    if tool and not problems:
        rc, out, err = run([tool, "--check", path], timeout=120)
        if rc == 2:
            problems.append("qpdf reports damage inside")
    return [p for p in problems if p]


def _count_pages(d):
    try:
        _, facts = rebuild(d)
        return facts.get("pages")
    except Exception:
        return None


def repair(path, name_for, note=None):
    out = name_for(".pdf")
    d = read_all(path, 1 << 31)
    head = d.find(b"%PDF-")
    if 0 < head < 1024:
        d = d[head:]
    qpdf = find_tool(["qpdf"])
    if qpdf:
        tmp = out + ".qpdf"
        rc, _, err = run([qpdf, "--object-streams=preserve", path, tmp], timeout=1800)
        if rc in (0, 3) and os.path.exists(tmp) and os.path.getsize(tmp) > 0:
            os.replace(tmp, out)
            rc2, npg, _ = run([qpdf, "--show-npages", out], timeout=120)
            pages = int(npg.strip() or 0) if rc2 in (0, 3) and npg.strip().isdigit() else None
            try:
                _, facts = rebuild(d)
                expected = facts.get("expected_pages")
            except Exception:
                expected = None
            saved = (pages / float(expected)) if (pages and expected) else None
            msg = "Rebuilt with qpdf: %s page%s open." % (pages if pages is not None else "the", "" if pages == 1 else "s")
            if expected and pages and pages < expected:
                msg = "Rebuilt with qpdf: %d of %d pages saved." % (pages, expected)
            return Outcome("repaired" if (saved is None or saved >= 1) else "partial", msg, saved, [out])
        if os.path.exists(tmp):
            os.remove(tmp)      # our own temp file
    new, f = rebuild(d)
    write_atomic(out, new)
    pages, exp = f["pages"], f["expected_pages"]
    bits = ["%d of %d pages saved" % (pages, exp) if exp > pages else "all %d page%s saved" % (pages, "" if pages == 1 else "s")]
    notes = []
    if f["truncated_streams"]:
        notes.append("%d page part%s cut off; the readable start was kept (%s may be incomplete)" % (
            f["truncated_streams"], " was" if f["truncated_streams"] == 1 else "s were",
            "that page" if f["truncated_streams"] == 1 else "those pages"))
    if f["missing_objects"]:
        notes.append("%d piece%s of the file (pictures, fonts or page content) were missing and show up blank"
                     % (f["missing_objects"], "s" if f["missing_objects"] != 1 else ""))
    if f.get("pages_from_contents"):
        notes.append("the page descriptions were lost; %d pages were rebuilt from their surviving contents (standard "
                     "fonts stand in for the original ones, pictures may be missing)" % f["pages_from_contents"])
    elif f["pages_rebuilt"]:
        notes.append("the list of pages was rebuilt; check that the page order is right")
    if f.get("damaged_streams"):
        notes.append("%d page part%s damaged inside; the readable start was kept"
                     % (f["damaged_streams"], " was" if f["damaged_streams"] == 1 else "s were"))
    if f["objstm_failed"]:
        notes.append("a compressed part holding page descriptions was damaged; everything before the damage was kept")
    saved = pages / float(exp) if exp else None
    whole = saved == 1 and not f["truncated_streams"] and not f["missing_objects"] and not f.get("damaged_streams") \
        and not f.get("pages_from_contents")
    return Outcome("repaired" if whole else "partial", "Rebuilt the PDF's index: " + ", ".join(bits) + ".",
                   saved, [out], notes)
