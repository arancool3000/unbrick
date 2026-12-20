#!/usr/bin/env python3
"""Make a corpus of genuinely broken files to test fixfile.py with.

    python3 make_corpus.py <folder> [--only kind,kind]

Writes <folder>/good/ (intact originals) and <folder>/broken/<kind>/ (damaged copies), plus
<folder>/manifest.json describing each damage. Media samples need ffmpeg; .7z samples need 7z/7zz;
the Mac's textutil adds real Word/ODF files. Everything else uses Python only.
The content is made-up test text: no personal data.
"""
import json, os, random, shutil, sqlite3, struct, subprocess, sys, zipfile, zlib

R = random.Random(20261220)
WORDS = ("repair stick broken file salvage index header picture sound archive table page paragraph camera "
         "battery recording document spreadsheet slide photo video database text zero recovery").split()


def sentence(n=12):
    return " ".join(R.choice(WORDS) for _ in range(n)).capitalize() + "."


def para_list(n):
    return ["%03d %s" % (i, sentence(R.randint(8, 25))) for i in range(n)]


def have(tool):
    return shutil.which(tool) is not None


def sh(cmd, **kw):
    return subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw).returncode == 0


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


TINY_PNG = None


def tiny_png(w=64, h=48):
    raw = b"".join(b"\x00" + bytes(v for x in range(w) for v in (x * 4 % 256, y * 5 % 256, (x + y) % 256)) for y in range(h))
    def ch(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b"")


# ---------------------------------------------------------------- Office files written the way Word/Excel do

CT = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/>%s</Types>'
OV = '<Override PartName="/%s" ContentType="%s"/>'
OX = "application/vnd.openxmlformats-officedocument."
RELS = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">%s</Relationships>'
REL = '<Relationship Id="%s" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/%s" Target="%s"/>'
CORE = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Test</dc:title><dc:creator>Unbrick test</dc:creator></cp:coreProperties>')
APP = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"><Application>Unbrick test</Application></Properties>'


def write_zip(path, parts):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts:
            if isinstance(data, str):
                data = data.encode("utf-8")
            z.writestr(name, data, compress_type=zipfile.ZIP_STORED if name == "mimetype" else zipfile.ZIP_DEFLATED)


def make_docx(path, paras):
    W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"'
    body = []
    for i, p in enumerate(paras):
        body.append('<w:p><w:pPr><w:pStyle w:val="Normal"/></w:pPr><w:r><w:rPr><w:b/></w:rPr><w:t xml:space="preserve">%s </w:t></w:r><w:r><w:t>%s</w:t></w:r></w:p>' % (esc(p[:4]), esc(p[4:])))
        if i == len(paras) // 3:
            body.append('<w:p><w:r><w:drawing><wp:inline><wp:extent cx="609600" cy="457200"/><wp:docPr id="1" name="Picture 1"/><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic><pic:nvPicPr><pic:cNvPr id="1" name="image1.png"/><pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip r:embed="rId9"/></pic:blipFill><pic:spPr/></pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>')
        if i == len(paras) // 2:
            body.append('<w:tbl><w:tblPr><w:tblW w:w="0" w:type="auto"/></w:tblPr><w:tblGrid><w:gridCol w:w="4000"/><w:gridCol w:w="4000"/></w:tblGrid>%s</w:tbl>' % "".join(
                '<w:tr><w:tc><w:p><w:r><w:t>cell %d a</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>cell %d b</w:t></w:r></w:p></w:tc></w:tr>' % (k, k) for k in range(20)))
    doc = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:document %s><w:body>%s<w:sectPr><w:headerReference w:type="default" r:id="rId8"/></w:sectPr></w:body></w:document>' % (W, "".join(body))
    styles = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:styles %s><w:style w:type="paragraph" w:styleId="Normal"><w:name w:val="Normal"/></w:style></w:styles>' % W
    settings = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:settings %s><w:zoom w:percent="100"/></w:settings>' % W
    fonts = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:fonts %s><w:font w:name="Calibri"/></w:fonts>' % W
    header = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:hdr %s><w:p><w:r><w:t>Header text</w:t></w:r></w:p></w:hdr>' % W
    ov = "".join(OV % (n, OX + "wordprocessingml." + t) for n, t in (
        ("word/document.xml", "document.main+xml"), ("word/styles.xml", "styles+xml"), ("word/settings.xml", "settings+xml"),
        ("word/fontTable.xml", "fontTable+xml"), ("word/header1.xml", "header+xml"))) + \
        OV % ("docProps/core.xml", "application/vnd.openxmlformats-package.core-properties+xml") + OV % ("docProps/app.xml", OX + "extended-properties+xml")
    write_zip(path, [
        ("[Content_Types].xml", CT % ov),
        ("_rels/.rels", RELS % (REL % ("rId1", "officeDocument", "word/document.xml") +
                                '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>' +
                                REL % ("rId3", "extended-properties", "docProps/app.xml"))),
        ("word/document.xml", doc),
        ("word/_rels/document.xml.rels", RELS % (REL % ("rId1", "styles", "styles.xml") + REL % ("rId2", "settings", "settings.xml") +
                                                 REL % ("rId3", "fontTable", "fontTable.xml") + REL % ("rId8", "header", "header1.xml") +
                                                 REL % ("rId9", "image", "media/image1.png"))),
        ("word/styles.xml", styles), ("word/settings.xml", settings), ("word/fontTable.xml", fonts),
        ("word/header1.xml", header), ("word/media/image1.png", tiny_png(320, 240)),
        ("docProps/core.xml", CORE), ("docProps/app.xml", APP)])


def make_xlsx(path, rows):
    S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    strings = []
    sheets = []
    for sh_i in range(2):
        rx = []
        for r in range(1, rows + 1):
            s = "%s %d-%d" % (R.choice(WORDS), sh_i, r)
            strings.append(s)
            rx.append('<row r="%d"><c r="A%d" t="s"><v>%d</v></c><c r="B%d" s="1"><v>%d</v></c><c r="C%d"><v>%.2f</v></c></row>' % (
                r, r, len(strings) - 1, r, r * 7, r, r * 1.5))
        sheets.append('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<worksheet %s><sheetData>%s</sheetData><pageMargins left="0.7" right="0.7" top="0.75" bottom="0.75" header="0.3" footer="0.3"/></worksheet>' % (S, "".join(rx)))
    sst = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<sst %s count="%d" uniqueCount="%d">%s</sst>' % (S, len(strings), len(strings), "".join("<si><t>%s</t></si>" % esc(x) for x in strings))
    wb = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<workbook %s><sheets><sheet name="First" sheetId="1" r:id="rId1"/><sheet name="Second" sheetId="2" r:id="rId2"/></sheets></workbook>' % S
    styles = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<styleSheet %s><fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts><fills count="1"><fill><patternFill patternType="none"/></fill></fills><borders count="1"><border/></borders><cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/><xf numFmtId="3" fontId="0" fillId="0" borderId="0"/></cellXfs></styleSheet>' % S
    ov = OV % ("xl/workbook.xml", OX + "spreadsheetml.sheet.main+xml") + OV % ("xl/worksheets/sheet1.xml", OX + "spreadsheetml.worksheet+xml") + \
        OV % ("xl/worksheets/sheet2.xml", OX + "spreadsheetml.worksheet+xml") + OV % ("xl/sharedStrings.xml", OX + "spreadsheetml.sharedStrings+xml") + \
        OV % ("xl/styles.xml", OX + "spreadsheetml.styles+xml")
    write_zip(path, [
        ("[Content_Types].xml", CT % ov), ("_rels/.rels", RELS % REL % ("rId1", "officeDocument", "xl/workbook.xml")),
        ("xl/workbook.xml", wb),
        ("xl/_rels/workbook.xml.rels", RELS % (REL % ("rId1", "worksheet", "worksheets/sheet1.xml") + REL % ("rId2", "worksheet", "worksheets/sheet2.xml") +
                                               REL % ("rId3", "sharedStrings", "sharedStrings.xml") + REL % ("rId4", "styles", "styles.xml"))),
        ("xl/worksheets/sheet1.xml", sheets[0]), ("xl/worksheets/sheet2.xml", sheets[1]),
        ("xl/sharedStrings.xml", sst), ("xl/styles.xml", styles)])


def make_pptx(path, n_slides):
    P = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
    sp = '<p:sp><p:nvSpPr><p:cNvPr id="%d" name="Text %d"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/><a:p><a:r><a:t>%s</a:t></a:r></a:p></p:txBody></p:sp>'
    tree = '<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>%s</p:spTree></p:cSld>'
    parts = []
    master = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<p:sldMaster %s>%s<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/><p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst></p:sldMaster>' % (P, tree % "")
    layout = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<p:sldLayout %s>%s</p:sldLayout>' % (P, tree % "")
    theme = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="T"><a:themeElements/></a:theme>'
    ov = OV % ("ppt/presentation.xml", OX + "presentationml.presentation.main+xml") + OV % ("ppt/slideMasters/slideMaster1.xml", OX + "presentationml.slideMaster+xml") + \
        OV % ("ppt/slideLayouts/slideLayout1.xml", OX + "presentationml.slideLayout+xml") + OV % ("ppt/theme/theme1.xml", OX + "theme+xml")
    prels = REL % ("rId1", "slideMaster", "slideMasters/slideMaster1.xml") + REL % ("rId2", "theme", "theme/theme1.xml")
    ids = ""
    for k in range(1, n_slides + 1):
        ov += OV % ("ppt/slides/slide%d.xml" % k, OX + "presentationml.slide+xml")
        prels += REL % ("rId%d" % (10 + k), "slide", "slides/slide%d.xml" % k)
        ids += '<p:sldId id="%d" r:id="rId%d"/>' % (255 + k, 10 + k)
        shapes = "".join(sp % (j + 2, j + 2, esc("Slide %d: %s" % (k, sentence()))) for j in range(4))
        parts.append(("ppt/slides/slide%d.xml" % k, '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<p:sld %s>%s</p:sld>' % (P, tree % shapes)))
        parts.append(("ppt/slides/_rels/slide%d.xml.rels" % k, RELS % REL % ("rId1", "slideLayout", "../slideLayouts/slideLayout1.xml")))
    pres = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<p:presentation %s><p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst><p:sldIdLst>%s</p:sldIdLst><p:sldSz cx="12192000" cy="6858000"/><p:notesSz cx="6858000" cy="9144000"/></p:presentation>' % (P, ids)
    write_zip(path, [("[Content_Types].xml", CT % ov), ("_rels/.rels", RELS % REL % ("rId1", "officeDocument", "ppt/presentation.xml")),
                     ("ppt/presentation.xml", pres), ("ppt/_rels/presentation.xml.rels", RELS % prels)] + parts + [
        ("ppt/slideMasters/slideMaster1.xml", master),
        ("ppt/slideMasters/_rels/slideMaster1.xml.rels", RELS % (REL % ("rId1", "slideLayout", "../slideLayouts/slideLayout1.xml") + REL % ("rId2", "theme", "../theme/theme1.xml"))),
        ("ppt/slideLayouts/slideLayout1.xml", layout),
        ("ppt/slideLayouts/_rels/slideLayout1.xml.rels", RELS % REL % ("rId1", "slideMaster", "../slideMasters/slideMaster1.xml")),
        ("ppt/theme/theme1.xml", theme)])


def make_odt(path, paras):
    content = ('<?xml version="1.0" encoding="UTF-8"?>\n<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
               'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" office:version="1.2"><office:body><office:text>%s</office:text></office:body></office:document-content>'
               % "".join("<text:p>%s</text:p>" % esc(p) for p in paras))
    manifest = ('<?xml version="1.0" encoding="UTF-8"?>\n<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.2">'
                '<manifest:file-entry manifest:full-path="/" manifest:media-type="application/vnd.oasis.opendocument.text"/>'
                '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
                '<manifest:file-entry manifest:full-path="styles.xml" manifest:media-type="text/xml"/>'
                '<manifest:file-entry manifest:full-path="meta.xml" manifest:media-type="text/xml"/></manifest:manifest>')
    styles = '<?xml version="1.0" encoding="UTF-8"?>\n<office:document-styles xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" office:version="1.2"/>'
    meta = '<?xml version="1.0" encoding="UTF-8"?>\n<office:document-meta xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" office:version="1.2"/>'
    write_zip(path, [("mimetype", "application/vnd.oasis.opendocument.text"), ("content.xml", content),
                     ("styles.xml", styles), ("meta.xml", meta), ("META-INF/manifest.xml", manifest)])


# ---------------------------------------------------------------- PDF

def make_pdf(path, pages, objstm=False):
    objs = {}
    font = 3
    objs[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objs[font] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    kids = []
    n = 4
    for k in range(pages):
        text = "BT /F1 12 Tf 72 720 Td (Page %d) Tj ET\n" % (k + 1)
        for line in range(30):
            text += "BT /F1 10 Tf 72 %d Td (%s) Tj ET\n" % (700 - 20 * line, sentence(10))
        stream = zlib.compress(text.encode("latin-1"))
        objs[n] = b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(stream) + stream + b"\nendstream"
        objs[n + 1] = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents %d 0 R /Resources << /Font << /F1 3 0 R >> >> >>" % n
        kids.append(n + 1); n += 2
    objs[2] = b"<< /Type /Pages /Count %d /Kids [%s] >>" % (pages, b" ".join(b"%d 0 R" % k for k in kids))
    out = [b"%PDF-1.5\n%\xe2\xe3\xcf\xd3\n"]; pos = len(out[0]); off = {}
    if not objstm:
        for num in sorted(objs):
            c = b"%d 0 obj\n" % num + objs[num] + b"\nendobj\n"; off[num] = pos; out.append(c); pos += len(c)
        x = b"xref\n0 %d\n0000000000 65535 f \n" % (n) + b"".join(b"%010d 00000 n \n" % off[i] for i in range(1, n))
        out.append(x + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (n, pos))
    else:
        inside = [num for num in sorted(objs) if b"stream" not in objs[num]]
        streams = [num for num in sorted(objs) if b"stream" in objs[num]]
        for num in streams:
            c = b"%d 0 obj\n" % num + objs[num] + b"\nendobj\n"; off[num] = pos; out.append(c); pos += len(c)
        hdr = b""; data = b""
        for num in inside:
            hdr += b"%d %d " % (num, len(data)); data += objs[num] + b"\n"
        comp = zlib.compress(hdr + data)
        sn = n; n += 1
        c = b"%d 0 obj\n<< /Type /ObjStm /N %d /First %d /Filter /FlateDecode /Length %d >>\nstream\n" % (sn, len(inside), len(hdr), len(comp)) + comp + b"\nendstream\nendobj\n"
        off[sn] = pos; out.append(c); pos += len(c)
        xn = n; n += 1
        rows = b""
        for i in range(n):
            if i == 0: rows += struct.pack(">BIH", 0, 0, 65535)
            elif i in off: rows += struct.pack(">BIH", 1, off[i], 0)
            elif i in inside: rows += struct.pack(">BIH", 2, sn, inside.index(i))
            elif i == xn: rows += struct.pack(">BIH", 1, pos, 0)
            else: rows += struct.pack(">BIH", 0, 0, 0)
        comp = zlib.compress(rows)
        c = b"%d 0 obj\n<< /Type /XRef /Size %d /W [1 4 2] /Root 1 0 R /Filter /FlateDecode /Length %d >>\nstream\n" % (xn, n, len(comp)) + comp + b"\nendstream\nendobj\n"
        out.append(c)
        out.append(b"startxref\n%d\n%%%%EOF\n" % pos)
    open(path, "wb").write(b"".join(out))


# ---------------------------------------------------------------- RAR 4 (stored), for testing extraction

def make_rar4(path, files):
    def crc16(b):
        return zlib.crc32(b) & 0xFFFF
    out = b"Rar!\x1a\x07\x00"
    mh = struct.pack("<BHH", 0x73, 0, 13) + b"\x00" * 6
    mh = struct.pack("<H", crc16(mh)) + mh
    out += mh
    for name, data in files:
        nb = name.encode()
        body = struct.pack("<BHH", 0x74, 0x8000, 32 + len(nb)) + struct.pack("<IIBIIBBHI", len(data), len(data), 2, zlib.crc32(data) & 0xFFFFFFFF,
                                                                          0x5A210000, 29, 0x30, len(nb), 0x20) + nb
        out += struct.pack("<H", crc16(body)) + body + data
    end = struct.pack("<BHH", 0x7B, 0x4000, 7)
    out += struct.pack("<H", crc16(end)) + end
    open(path, "wb").write(out)


# ---------------------------------------------------------------- damage

def truncate(src, dst, frac):
    b = open(src, "rb").read(); open(dst, "wb").write(b[:int(len(b) * frac)])


def corrupt(src, dst, at_frac, n, seed=1):
    b = bytearray(open(src, "rb").read()); r = random.Random(seed)
    s = int(len(b) * at_frac)
    for i in range(s, min(len(b), s + n)):
        b[i] = r.randrange(256)
    open(dst, "wb").write(bytes(b))


def zero_range(src, dst, start, n):
    b = bytearray(open(src, "rb").read())
    if start < 0: start = len(b) + start
    b[start:start + n] = b"\x00" * len(b[start:start + n])
    open(dst, "wb").write(bytes(b))


def remove_box(src, dst, box):
    b = open(src, "rb").read(); i = 0
    while i + 8 <= len(b):
        ln = struct.unpack(">I", b[i:i + 4])[0]
        if b[i + 4:i + 8] == box:
            open(dst, "wb").write(b[:i] + b[i + ln:]); return
        i += ln
    raise SystemExit("no %s box" % box)


# ---------------------------------------------------------------- build

def main(argv):
    root = argv[0]; only = None
    if "--only" in argv:
        only = set(argv[argv.index("--only") + 1].split(","))
    good = os.path.join(root, "good"); broken = os.path.join(root, "broken")
    os.makedirs(good, exist_ok=True)
    man = []
    def add(kind, src, name, how, fn, *a):
        d = os.path.join(broken, kind); os.makedirs(d, exist_ok=True)
        dst = os.path.join(d, name)
        fn(src, dst, *a)
        man.append({"kind": kind, "file": os.path.relpath(dst, root), "original": os.path.relpath(src, root), "damage": how})
    def want(k):
        return only is None or k in only

    if want("office"):
        paras = para_list(400)
        open(os.path.join(good, "paras.json"), "w").write(json.dumps(paras))
        g = os.path.join(good, "report.docx"); make_docx(g, paras)
        add("docx", g, "report cut at 60%.docx", "truncated at 60%", truncate, 0.6)
        add("docx", g, "report cut at 35%.docx", "truncated at 35%", truncate, 0.35)
        add("docx", g, "report bytes smashed.docx", "300 random bytes inside document.xml", corrupt, 0.2, 300)
        add("docx", g, "report no index.docx", "central directory zeroed", zero_range, -900, 900)
        add("docx", g, "report zeroed start.docx", "first 2 KB zeroed", zero_range, 0, 2048)
        g = os.path.join(good, "budget.xlsx"); make_xlsx(g, 600)
        add("xlsx", g, "budget cut at 50%.xlsx", "truncated at 50%", truncate, 0.5)
        add("xlsx", g, "budget cut at 85%.xlsx", "truncated at 85%", truncate, 0.85)
        add("xlsx", g, "budget bytes smashed.xlsx", "200 random bytes at 40%", corrupt, 0.4, 200)
        g = os.path.join(good, "slides.pptx"); make_pptx(g, 12)
        add("pptx", g, "slides cut at 60%.pptx", "truncated at 60%", truncate, 0.6)
        add("pptx", g, "slides bytes smashed.pptx", "100 random bytes at 30%", corrupt, 0.3, 100)
        g = os.path.join(good, "letter.odt"); make_odt(g, paras)
        add("odf", g, "letter cut at 70%.odt", "truncated at 70%", truncate, 0.7)
        add("odf", g, "letter no index.odt", "central directory zeroed", zero_range, -500, 500)
        if have("textutil"):
            t = os.path.join(good, "notes.txt"); open(t, "w").write("\n\n".join(paras))
            for ext in ("docx", "odt"):
                g = os.path.join(good, "notes-textutil." + ext)
                if sh(["textutil", "-convert", ext, t, "-output", g]):
                    add("docx" if ext == "docx" else "odf", g, "notes textutil cut 55%." + ext, "Mac textutil file truncated at 55%", truncate, 0.55)
    if want("zip"):
        g = os.path.join(good, "photos.zip")
        with zipfile.ZipFile(g, "w", zipfile.ZIP_DEFLATED) as z:
            for k in range(20):
                z.writestr("folder/file%02d.txt" % k, "\n".join(para_list(40)))
            z.writestr("pic.png", tiny_png(200, 200))
        add("zip", g, "photos cut at 50%.zip", "truncated at 50%", truncate, 0.5)
        add("zip", g, "photos bytes smashed.zip", "200 random bytes at 30%", corrupt, 0.3, 200)
        add("zip", g, "photos no index.zip", "central directory zeroed", zero_range, -1200, 1200)
    if want("pdf"):
        g = os.path.join(good, "manual.pdf"); make_pdf(g, 20)
        add("pdf", g, "manual cut at 70%.pdf", "truncated at 70% (index and last pages lost)", truncate, 0.7)
        add("pdf", g, "manual cut at 98%.pdf", "truncated at 98% (index lost)", truncate, 0.98)
        add("pdf", g, "manual index zeroed.pdf", "cross-reference table zeroed", lambda s, d: zero_range(s, d, open(s, "rb").read().rfind(b"xref"), 400))
        add("pdf", g, "manual bytes smashed.pdf", "500 random bytes at 50%", corrupt, 0.5, 500)
        def shifted(s, d):
            b = open(s, "rb").read(); i = b.find(b"\n", 10) + 1
            open(d, "wb").write(b[:i] + b"% junk inserted by a bad copy tool\n" * 3 + b[i:])
        add("pdf", g, "manual offsets wrong.pdf", "bytes inserted near the start (every index entry points wrong)", shifted)
        g = os.path.join(good, "modern.pdf"); make_pdf(g, 10, objstm=True)
        add("pdf", g, "modern cut at 90%.pdf", "PDF 1.5 object streams, truncated at 90%", truncate, 0.9)
        add("pdf", g, "modern xref smashed.pdf", "PDF 1.5 xref stream corrupted", lambda s, d: corrupt(s, d, 0.97, 60))
    if want("media") and have("ffmpeg"):
        ff = ["ffmpeg", "-y", "-v", "error"]
        g = os.path.join(good, "photo.jpg")
        sh(ff + ["-f", "lavfi", "-i", "testsrc2=size=1280x720", "-frames:v", "1", "-pix_fmt", "yuvj420p", "-q:v", "3", "-huffman", "default", g])
        g2 = os.path.join(good, "photo2.jpg")
        sh(ff + ["-f", "lavfi", "-i", "mandelbrot=size=1280x720", "-frames:v", "1", "-pix_fmt", "yuvj420p", "-q:v", "3", "-huffman", "default", g2])
        add("jpeg", g, "photo cut at 45%.jpg", "truncated at 45%", truncate, 0.45)
        add("jpeg", g, "photo cut at 80%.jpg", "truncated at 80%", truncate, 0.8)
        add("jpeg", g, "photo bytes smashed.jpg", "50 random bytes at 60% of the picture data", corrupt, 0.6, 50)
        def no_dht(s, d):
            b = open(s, "rb").read(); out = b[:2]; i = 2
            while i < len(b):
                m = b[i + 1]; L = struct.unpack(">H", b[i + 2:i + 4])[0]
                if m == 0xDA:
                    out += b[i:]; break
                if m != 0xC4: out += b[i:i + 2 + L]
                i += 2 + L
            open(d, "wb").write(out)
        add("jpeg", g, "photo no huffman tables.jpg", "Huffman tables removed (webcam/MJPEG style frame)", no_dht)
        # header smashed, with a good photo from the "same camera" next to it
        d = os.path.join(broken, "jpeg"); os.makedirs(d, exist_ok=True)
        shutil.copy(g2, os.path.join(d, "IMG_0001.jpg"))
        hdr = open(g, "rb").read().find(b"\xff\xda")
        add("jpeg", g, "IMG_0002.jpg", "whole header zeroed (needs the same camera's photo IMG_0001.jpg)", zero_range, 0, hdr)
        man[-1]["needs_ref"] = True
        gp = os.path.join(good, "picture.png")
        sh(ff + ["-f", "lavfi", "-i", "testsrc=size=640x480", "-frames:v", "1", gp])
        def crc_only(s, d):
            b = bytearray(open(s, "rb").read()); k = b.find(b"IDAT"); L = struct.unpack(">I", b[k - 4:k])[0]
            b[k + 4 + L] ^= 0xFF; open(d, "wb").write(bytes(b))
        add("png", gp, "picture bad checksum.png", "IDAT checksum flipped", crc_only)
        add("png", gp, "picture cut at 60%.png", "truncated at 60%", truncate, 0.6)
        add("png", gp, "picture bytes smashed.png", "40 random bytes at 50%", corrupt, 0.5, 40)
        def textmode(s, d):
            b = open(s, "rb").read(); open(d, "wb").write(b[:4] + b"\n" + b[6:])
        add("png", gp, "picture text-mode copy.png", "signature damaged by a text-mode transfer", textmode)
        # videos: a "camera" that writes moov at the end; one reference clip, one interrupted clip
        for ext, vc in (("mp4", "libx264"), ("mov", "libx264")):
            ref = os.path.join(good, "GOPR0001." + ext); clip = os.path.join(good, "GOPR0002." + ext)
            common = ["-c:v", vc, "-preset", "veryfast", "-g", "30", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k"]
            sh(ff + ["-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30", "-f", "lavfi", "-i", "sine=frequency=440", "-t", "6"] + common + [ref])
            sh(ff + ["-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30", "-f", "lavfi", "-i", "sine=frequency=660", "-t", "20"] + common + [clip])
            d = os.path.join(broken, "mp4"); os.makedirs(d, exist_ok=True)
            shutil.copy(ref, os.path.join(d, "GOPR0001." + ext))
            add("mp4", clip, "GOPR0002 battery died." + ext, "truncated at 75%% (moov lost: recording stopped) [%s]" % ext, truncate, 0.75)
            man[-1]["needs_ref"] = True
            add("mp4", clip, "GOPR0002 no moov." + ext, "moov atom deleted [%s]" % ext, remove_box, b"moov")
            man[-1]["needs_ref"] = True
        fs = os.path.join(good, "download.mp4")
        sh(ff + ["-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25", "-f", "lavfi", "-i", "sine", "-t", "12", "-c:v", "libx264",
                 "-preset", "veryfast", "-c:a", "aac", "-movflags", "+faststart", fs])
        add("mp4", fs, "download cut at 60%.mp4", "fast-start file (index first) truncated at 60%", truncate, 0.6)
        ga = os.path.join(good, "song.mp3")
        sh(ff + ["-f", "lavfi", "-i", "sine=frequency=330:duration=30", "-c:a", "libmp3lame", "-q:a", "4", "-metadata", "title=Test", ga])
        add("mp3", ga, "song cut at 70%.mp3", "VBR file truncated at 70% (wrong length stored)", truncate, 0.7)
        add("mp3", ga, "song bytes smashed.mp3", "3000 random bytes at 40%", corrupt, 0.4, 3000)
        def bad_id3(s, d):
            b = bytearray(open(s, "rb").read()); b[6:10] = b"\xff\xff\xff\xff"; open(d, "wb").write(bytes(b))
        add("mp3", ga, "song tag damaged.mp3", "ID3 tag size field destroyed", bad_id3)
        gw = os.path.join(good, "memo.wav")
        sh(ff + ["-f", "lavfi", "-i", "sine=frequency=500:duration=12", "-ac", "2", "-c:a", "pcm_s16le", gw])
        def crash_sizes(s, d):
            b = bytearray(open(s, "rb").read()); b[4:8] = b"\0\0\0\0"; k = b.find(b"data"); b[k + 4:k + 8] = b"\0\0\0\0"
            open(d, "wb").write(bytes(b))
        add("wav", gw, "memo recorder crashed.wav", "RIFF and data sizes 0 (recording never finished)", crash_sizes)
        add("wav", gw, "memo cut at 60%.wav", "truncated at 60%", truncate, 0.6)
        d = os.path.join(broken, "wav"); os.makedirs(d, exist_ok=True)
        shutil.copy(gw, os.path.join(d, "memo-ok.wav"))
        add("wav", gw, "memo header zeroed.wav", "first 44 bytes zeroed (format must come from memo-ok.wav)", zero_range, 0, 44)
    if want("7z") and (have("7z") or have("7zz")):
        tool = "7zz" if have("7zz") else "7z"
        src = os.path.join(good, "7zsrc"); os.makedirs(src, exist_ok=True)
        for k in range(8):
            open(os.path.join(src, "doc%02d.txt" % k), "w").write("\n".join(para_list(60)))
        open(os.path.join(src, "pic.png"), "wb").write(tiny_png(300, 200))
        make_pdf(os.path.join(src, "small.pdf"), 3)
        g = os.path.join(good, "backup.7z")
        if os.path.exists(g): os.remove(g)
        sh([tool, "a", "-t7z", "-mx=5", g, src + "/."])
        add("7z", g, "backup cut at 70%.7z", "truncated at 70% (file list lost)", truncate, 0.7)
        add("7z", g, "backup bytes smashed.7z", "100 random bytes at 50%", corrupt, 0.5, 100)
        g = os.path.join(good, "backup-nonsolid.7z")
        if os.path.exists(g): os.remove(g)
        sh([tool, "a", "-t7z", "-ms=off", "-mx=5", g, src + "/."])
        add("7z", g, "nonsolid bytes smashed.7z", "100 random bytes at 50% (non-solid)", corrupt, 0.5, 100)
    if want("rar"):
        g = os.path.join(good, "old.rar")
        rs = [("part%02d.txt" % k, "\n".join(para_list(30)).encode()) for k in range(6)]
        os.makedirs(os.path.join(good, "rarsrc"), exist_ok=True)
        for n, data in rs:
            open(os.path.join(good, "rarsrc", n), "wb").write(data)
        make_rar4(g, rs)
        add("rar", g, "old cut at 60%.rar", "truncated at 60%", truncate, 0.6)
        add("rar", g, "old bytes smashed.rar", "50 random bytes at 40%", corrupt, 0.4, 50)
    if want("sqlite"):
        g = os.path.join(good, "app.db")
        if os.path.exists(g): os.remove(g)
        con = sqlite3.connect(g)
        con.execute("CREATE TABLE people (id INTEGER PRIMARY KEY, name TEXT, note TEXT, score REAL)")
        con.execute("CREATE TABLE visits (url TEXT, title TEXT, count INTEGER)")
        con.execute("CREATE TABLE blobs (k TEXT, data BLOB)")
        con.execute("CREATE INDEX ix_visits ON visits(url)")
        for i in range(3000):
            con.execute("INSERT INTO people (name, note, score) VALUES (?,?,?)", ("person %d" % i, sentence(), i * 0.5))
            con.execute("INSERT INTO visits VALUES (?,?,?)", ("https://example.org/%d" % i, sentence(6), i))
        for i in range(30):
            con.execute("INSERT INTO blobs VALUES (?,?)", ("b%d" % i, os.urandom(6000)))
        con.commit(); con.close()
        add("sqlite", g, "app page smashed.db", "4 KB of random bytes at 50%", corrupt, 0.5, 4096)
        add("sqlite", g, "app header zeroed.db", "first 100 bytes (database header) zeroed", zero_range, 0, 100)
        add("sqlite", g, "app first page zeroed.db", "first page zeroed (table list lost)", zero_range, 0, 4096)
        add("sqlite", g, "app cut at 70%.db", "truncated at 70%", truncate, 0.7)
    if want("text"):
        lines = ["Line %d: café crème brûlée – naïve résumé" % i for i in range(200)]
        g = os.path.join(good, "notes-utf8.txt"); open(g, "w", encoding="utf-8").write("\n".join(lines) + "\n")
        def mixed(s, d):
            ls = open(s, encoding="utf-8").read().split("\n")
            out = b"\n".join(l.encode("cp1252") if i % 3 == 0 else l.encode("utf-8") for i, l in enumerate(ls))
            open(d, "wb").write(out)
        add("text", g, "notes mixed encodings.txt", "every third line saved in Windows-1252", mixed)
        def moji(s, d):
            ls = open(s, encoding="utf-8").read().split("\n")
            out = "\n".join(l.encode("utf-8").decode("cp1252", "replace") if i % 4 == 0 else l for i, l in enumerate(ls))
            open(d, "w", encoding="utf-8").write(out)
        add("text", g, "notes garbled accents.txt", "every fourth line double-encoded (Ã© style)", moji)
        def nulls(s, d):
            b = open(s, "rb").read(); i = len(b) // 2
            open(d, "wb").write(b[:i] + b"\x00" * 4096 + b[i:])
        add("text", g, "notes crash zeros.txt", "4 KB block of zero bytes in the middle (crash)", nulls)
    if want("empty"):
        d = os.path.join(broken, "empty"); os.makedirs(d, exist_ok=True)
        open(os.path.join(d, "thesis.docx"), "wb").close()
        open(os.path.join(d, "holiday.jpg"), "wb").write(b"\x00" * 300000)
        man.append({"kind": "empty", "file": "broken/empty/thesis.docx", "original": None, "damage": "0 bytes"})
        man.append({"kind": "empty", "file": "broken/empty/holiday.jpg", "original": None, "damage": "all zeros"})
    mp = os.path.join(root, "manifest.json")
    old = json.load(open(mp)) if os.path.exists(mp) else []
    keep = [m for m in old if m["file"] not in set(x["file"] for x in man)]
    json.dump(keep + man, open(mp, "w"), indent=1)
    print("made %d broken samples in %s" % (len(man), broken))


if __name__ == "__main__":
    main(sys.argv[1:])
