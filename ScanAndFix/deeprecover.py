#!/usr/bin/env python3
"""Deep Recovery: finds surviving copies of a file that was deleted, damaged or overwritten, repairs damaged
files, and (only when asked) fills a damaged part of a photo with a clearly labelled computer guess.

  python3 deeprecover.py --name "budget 2024" [--type xlsx] [--date 2026-11] [--where FOLDER]... [--carve DRIVE]
  python3 deeprecover.py repair FILE [--reference GOOD_FILE_FROM_SAME_CAMERA] [--ai] [--region X,Y,W,H]
  python3 deeprecover.py snapshots        (lists the earlier versions this computer keeps; changes nothing)
  python3 deeprecover.py places [--json]  (drives that can safely hold the copies; changes nothing)

Where it looks (all read-only):
  1 earlier versions   Time Machine local snapshots, Windows shadow copies and File History, btrfs/LVM/snapper/
                       Timeshift snapshots, the Trash / Recycle Bin
  2 app copies         Office AutoRecovery and unsaved files, Word temp files, LibreOffice backups, editor swap
                       files, browser caches and download history, thumbnail caches, mail attachment caches,
                       OneDrive / Google Drive / Dropbox / iCloud folders and their local caches
  3 memory             pagefile.sys, swapfile.sys, hiberfil.sys, Linux swap: pictures, documents and text pieces
  4 free space         PhotoRec carves the drive's unused space (only with --carve DRIVE)
Then it checks what it found and repairs damaged photos, videos, ZIP/Office files and PDFs.

Results go to Recovered/deep-<date>/ on the stick, or to a drive picked with --save-to DRIVE (or by making a folder called
"Unbrick Recovered" on it), with report.txt (plain English) and report.json (for the app). Files that are still on the computer
are listed, not copied. Without a drive apart from the one being recovered it only lists what it finds: writing there could destroy what is left.
Anything filled in by a guess is saved as "<name> (reconstructed, not original).png" and never replaces a file.
Python 3 standard library only. Works on Mac, Linux / Raspberry Pi and Windows.
"""
import argparse, bisect, contextlib, datetime, difflib, functools, glob, hashlib, html, io, json, mmap, os, platform, plistlib, re
import shutil, sqlite3, struct, subprocess, sys, tempfile, time, unicodedata, urllib.parse, zipfile, zlib

OS = platform.system()          # Darwin / Linux / Windows
RESCUE = OS == "Linux" and os.environ.get("UNBRICK_RESCUE") == "1"      # running from the stick's own system
DRIVES = ("/mnt/*", "/media/*/*", "/run/media/*/*")      # where Linux opens other drives
THRESH = 0.6                    # same cut-off as recover.sh
NOW = datetime.datetime.now()

# ----------------------------------------------------------------------------------------------- small helpers

def say(msg=""):
    try: print(msg, flush=True)
    except UnicodeEncodeError: print(msg.encode("ascii", "replace").decode(), flush=True)

def run(cmd, timeout=120, env=None):
    """Run a command, never raise. Returns (exit code, output text). env: extra environment variables."""
    kw = {}
    if OS == "Windows": kw["creationflags"] = 0x08000000      # no console window
    if env: kw["env"] = dict(os.environ, **env)
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                           timeout=timeout, **kw)
        return r.returncode, r.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError, ValueError):
        return 127, ""

def is_admin():
    if OS == "Windows":
        try:
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    return os.geteuid() == 0

def find_stick(explicit=None):
    if explicit: return os.path.abspath(explicit)
    if os.environ.get("UNBRICK_STICK"): return os.environ["UNBRICK_STICK"]
    p = os.path.dirname(os.path.abspath(__file__))
    for _ in range(8):
        if os.path.isdir(os.path.join(p, "ScanAndFix")): return p
        p = os.path.dirname(p)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

def safe_name(name, limit=150):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .") or "file"
    if len(name) > limit or len(os.fsencode(name)) > limit + 50:       # drives count bytes: a Chinese letter is 3
        stem, ext = os.path.splitext(name); ext = ext[:20]; stem = stem[:limit - len(ext)]
        while len(os.fsencode(stem + ext)) > limit + 50: stem = stem[:-1]
        name = stem + ext
    return name

def new_out_dir(folder):
    """A fresh deep-<date> folder in the folder for recovered files (never reused, so no report is overwritten)."""
    base = os.path.join(folder, "deep-" + datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")); p = base; n = 2
    while os.path.exists(p): p = f"{base}-{n}"; n += 1
    os.makedirs(p); return p

def unique_path(folder, name):
    os.makedirs(folder, exist_ok=True)
    p = os.path.join(folder, safe_name(name)); stem, ext = os.path.splitext(p); n = 2
    while os.path.exists(p):
        p = f"{stem} ({n}){ext}"; n += 1
    return p

def fmt_time(t):
    try: return datetime.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M")
    except (OverflowError, OSError, ValueError, TypeError): return "unknown date"

def human(n):
    for u in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB": return f"{n:.0f} {u}" if u == "bytes" else f"{n:.1f} {u}"
        n /= 1024.0

def many(n, one, more=None):
    return f"{n:,} {one if n == 1 else more or one + ('es' if one.endswith('ch') else 's')}"

def open_map(path):
    """Read-only memory map of a file (empty file -> b'')."""
    f = open(path, "rb")
    try:
        if os.fstat(f.fileno()).st_size == 0: f.close(); return None, b""
        return f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
    except (OSError, ValueError):
        data = f.read(); f.close(); return None, data

# ----------------------------------------------------------------------------------------- what the person lost

IMG = {"jpg", "jpeg", "png", "gif", "heic", "heif", "bmp", "tif", "tiff", "webp", "dng", "cr2", "nef", "arw", "avif"}
WORDDOC = {"doc", "docx", "docm", "dot", "dotx", "odt", "rtf", "asd", "wbk", "pages"}
SHEET = {"xls", "xlsx", "xlsm", "xlsb", "ods", "csv", "numbers", "xar"}
SLIDES = {"ppt", "pptx", "pptm", "odp", "key"}
VIDEO = {"mp4", "mov", "m4v", "3gp", "avi", "mkv", "wmv"}
AUDIO = {"mp3", "m4a", "wav", "aac", "flac", "ogg"}
GROUPS = {"photo": IMG, "picture": IMG, "image": IMG, "pic": IMG, "jpg": IMG & {"jpg", "jpeg"}, "jpeg": {"jpg", "jpeg"},
          "document": WORDDOC | {"pdf", "txt"}, "doc": WORDDOC, "word": WORDDOC, "docx": {"docx", "asd", "wbk"},
          "spreadsheet": SHEET, "excel": SHEET, "sheet": SHEET, "xlsx": {"xlsx", "xar"}, "xls": {"xls", "xar"},
          "presentation": SLIDES, "powerpoint": SLIDES, "slide": SLIDES, "video": VIDEO, "movie": VIDEO,
          "audio": AUDIO, "music": AUDIO, "song": AUDIO, "text": {"txt", "md", "rtf"}, "note": {"txt", "md", "rtf"},
          "mail": {"eml", "emlx", "msg", "mbox"}, "email": {"eml", "emlx", "msg", "mbox"},
          "archive": {"zip", "7z", "rar", "gz", "tar"}, "tif": {"tif", "tiff"}}

KINDS = {"photo", "picture", "image", "pic", "document", "spreadsheet", "presentation", "powerpoint", "video", "movie", "song", "music", "email"}

def expand_types(text):
    out = set()
    for t in re.split(r"[\s,;/]+", (text or "").lower()):
        t = t.strip(".")
        if not t: continue
        out |= GROUPS.get(t, GROUPS.get(t.rstrip("s"), {t}))
    return out

def parse_when(text):
    """'2026-11', '2026-11-15', '2026', 'today', 'yesterday', 'last week', '3 days ago', 'november 2026' -> (start, end)."""
    s = (text or "").strip().lower()
    if not s: return None
    today = datetime.date.today(); D = datetime.timedelta
    if s == "today": return today, today
    if s == "yesterday": return today - D(1), today - D(1)
    if s in ("this week", "last week"): return (today - D(7), today) if s == "this week" else (today - D(14), today - D(6))
    if s in ("this month", "last month"): return (today - D(31), today) if s == "this month" else (today - D(62), today - D(28))
    m = re.fullmatch(r"(\d+)\s*(day|week|month|year)s?\s*ago", s)
    if m:
        n, unit = int(m.group(1)), m.group(2); days = {"day": 1, "week": 7, "month": 30, "year": 365}[unit] * n
        slack = max(1, days // 4)
        try: c = today - D(days); return c - D(slack), c + D(slack)
        except OverflowError: raise ValueError("date")
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m: d = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3))); return d, d
    m = re.fullmatch(r"(\d{4})-(\d{1,2})", s)
    if m:
        y, mo = int(m.group(1)), int(m.group(2)); start = datetime.date(y, mo, 1)
        return start, (datetime.date(y + mo // 12, mo % 12 + 1, 1) - D(1))
    m = re.fullmatch(r"(\d{4})", s)
    if m: return datetime.date(int(s), 1, 1), datetime.date(int(s), 12, 31)
    months = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
    m = re.fullmatch(r"([a-z]{3})[a-z]*\.?\s*(\d{4})?", s)
    if m and m.group(1) in months:
        mo = months.index(m.group(1)) + 1; y = int(m.group(2) or today.year)
        if not m.group(2) and mo > today.month: y -= 1
        return parse_when(f"{y}-{mo}")
    raise ValueError("date")

TOKEN = re.compile(r"[\W_]+")
SUB = re.compile(r"[^\W\d_]+|\d+")
YEAR = re.compile(r"(?:19|20)\d\d")
FILLER = {"the", "my", "our", "of", "and", "for", "from", "with", "in", "to", "file", "files"}

def fold(text):
    """Lower case without accents, however they were stored (Macs write them in two pieces): Müller -> muller."""
    text = text.lower()
    return text if text.isascii() else "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))

def words_of(text, limit=20000):
    """Words of a name or text, lower case, plus letter/number pieces (Budget2024 -> budget2024, budget, 2024)."""
    out = set()
    for w in TOKEN.split(fold(text))[:limit]:
        if len(w) > 1:
            out.add(w)
            if not w.isalpha() and not w.isdigit(): out.update(x for x in SUB.findall(w) if len(x) > 1)
    return out

@functools.lru_cache(200_000)
def near(a, b, part):
    """How alike two words are: 0, or 0.7 to 1. part: the start or a good piece of a longer word counts too (wed, weddingspeech)."""
    if b.isdigit(): return 0.0
    if part and len(a) < len(b) and (len(a) >= 3 or not a.isascii()):
        if b.startswith(a): return 0.9
        if (len(a) >= 4 or not a.isascii()) and a in b: return 0.85
    if 2 * min(len(a), len(b)) < 0.7 * (len(a) + len(b)): return 0.0
    sm = difflib.SequenceMatcher(None, a, b)
    if sm.quick_ratio() < 0.7: return 0.0
    r = sm.ratio(); return r if r >= 0.7 else 0.0

def closeness(want, have, part=False):
    """Each wanted word scores by its closest word (typos allowed); the average. Numbers must be the same number: 2026 is not
    a typo for 2024. Only a year that is missing or different leaves some doubt."""
    if not want: return 0.0
    tot = 0.0
    for a in want:
        if a in have: tot += 1
        elif a.isdigit(): tot += 0.3 if YEAR.fullmatch(a) else 0.0
        else: tot += max((near(a, b, part) for b in have), default=0.0)
    return tot / len(want)

class Want:
    def __init__(self, name="", types="", when=""):
        self.text = (name or "").strip()
        words = [w for w in TOKEN.split(fold(self.text)) if len(w) > 1]
        self.all = [w for w in words if w not in FILLER] or words
        self.types = expand_types(types)
        kinds = [] if self.types else [w for w in self.all if w.rstrip("s") in KINDS]      # "holiday photos": pictures about holiday
        self.words = [w for w in self.all if w not in kinds]
        if kinds: self.types = expand_types(" ".join(kinds))
        self.guessed = bool(kinds); self.memo = {}
        self.raw = [w for w in re.split(r"[\W_]+", self.text.lower()) if len(w) > 2 and fold(w) in self.words]     # as typed, to find in memory
        self.when = parse_when(when)
        self.typetext = (types or "").strip(); self.whentext = (when or "").strip()

    def anything(self): return bool(self.words or self.types or self.when)

    def wants_pictures(self): return not self.types or bool(self.types & IMG)

    def name_score(self, name):
        if name not in self.memo:                            # the same names come back in every snapshot
            have = words_of(name); self.memo[name] = closeness(self.words, have, True), self.guessed and closeness(self.all, have, True) >= 0.9
        return self.memo[name]

    def score(self, name, mtime=None, kind=None, text=None):
        """(0..1 confidence, plain reason). name: file name; text: contents, if worth reading."""
        ns, exact = self.name_score(name)
        if self.words and ns < 0.45 and not text: return 0.0, ""
        why = []; ext = os.path.splitext(name)[1].lower().lstrip("."); types = self.types
        if exact: types = None                               # really called "holiday photos.zip"
        if self.words:
            cs = closeness(self.words, words_of(text)) * 0.95 if text and ns < 1 else 0.0
            base = max(ns, cs)
            if base < 0.45: return 0.0, ""
            why.append(("the name matches" if ns >= cs else "the contents match") + f" your words {base * 100:.0f}%")
        else:
            base = 0.75
        if types:
            if {ext, kind} & types: why.append(f"type {kind or ext}")
            else: base *= 0.55; why.append(f"different type ({kind or ext or 'unknown'})")
        if self.when and mtime:
            try:
                d = datetime.date.fromtimestamp(mtime); lo, hi = self.when
                off = (lo - d).days if d < lo else (d - hi).days if d > hi else 0
                if off <= 2: why.append(f"dated {d} (matches your date)")
                else: base *= max(0.6, 1 - off / 120.0); why.append(f"dated {d}")
            except (OverflowError, OSError, ValueError):
                pass
        return min(base, 1.0), "; ".join(why)

# ------------------------------------------------------------------------------------- recognising file types

def zip_kind(head):
    if b"mimetypeapplication/vnd.oasis.opendocument.text" in head: return "odt"
    if b"mimetypeapplication/vnd.oasis.opendocument.spreadsheet" in head: return "ods"
    if b"mimetypeapplication/vnd.oasis.opendocument.presentation" in head: return "odp"
    for tag, k in ((b"word/", "docx"), (b"xl/", "xlsx"), (b"ppt/", "pptx")):
        if tag in head: return k
    return "zip"

def magic_kind(head):
    if head.startswith(b"\xff\xd8\xff"): return "jpg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"): return "png"
    if head.startswith(b"GIF8"): return "gif"
    if head[:1024].find(b"%PDF-") >= 0: return "pdf"
    if head.startswith(b"PK\x03\x04"): return zip_kind(head)
    if head.startswith(b"{\\rtf"): return "rtf"
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"): return "doc"
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in (b"avif", b"avis"): return "avif"
        return "mov" if brand == b"qt  " else "heic" if brand in (b"heic", b"heix", b"mif1", b"msf1") else "mp4"
    if head.startswith(b"ID3"): return "mp3"
    if head.startswith(b"RIFF") and head[8:12] == b"WAVE": return "wav"
    if head.startswith(b"b0VIM "): return "vimswap"
    if head.startswith(b"BM") and len(head) > 30 and head[14] in (12, 40, 56, 108, 124): return "bmp"
    return None

def quick_kind(path, want, force=False):
    """The extension, or the real type from the contents when the extension doesn't already match."""
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    if force or (want.types and ext not in want.types and (ext in ("", "tmp", "bak", "dat", "old") or len(ext) > 5)):
        return kind_of(path)
    return ext

def kind_of(path):
    try:
        with open(path, "rb") as f: head = f.read(65536)
    except OSError:
        head = b""
    return magic_kind(head) or os.path.splitext(path)[1].lower().lstrip(".")

ZIPDOCS = {"zip", "docx", "xlsx", "pptx", "odt", "ods", "odp", "docm", "xlsm", "pptm", "epub", "jar", "apk"}

# -------------------------------------------------------------------------------------------- text extraction

XML_BREAK = re.compile(rb"</(?:w:p|a:p|text:p|text:h|row|si|p)>|<w:br\s*/>|<text:line-break\s*/>|<br\s*/?>", re.I)
XML_TAB = re.compile(rb"</c>|<w:tab\s*/>|</td>", re.I)
TAGS = re.compile(rb"<[^>]{0,4000}>")
SKIP_PARTS = re.compile(r"(styles|theme|settings|fontTable|webSettings|Content_Types|\.rels|numbering|app\.xml|core\.xml|"
                        r"manifest|meta\.xml|calcChain|printerSettings|vbaProject|customXml)", re.I)

def xml_text(b):
    b = XML_TAB.sub(b"\t", XML_BREAK.sub(b"\n", b))
    t = html.unescape(TAGS.sub(b"", b).decode("utf-8", "replace"))
    return re.sub(r"\n\s*\n+", "\n\n", t).strip()

def printable_text(b, minlen=6):
    """Readable runs of text in any bytes: UTF-8 / Latin and UTF-16 (Windows) text."""
    parts = []
    for m in re.finditer(rb"(?:[\t\n\r\x20-\x7e]|[\xc2-\xf4][\x80-\xbf]{1,3}){%d,}" % minlen, b):
        parts.append(m.group().decode("utf-8", "replace"))
    for m in re.finditer(rb"(?:[\t\n\r\x20-\x7e]\x00){%d,}" % minlen, b):
        parts.append(m.group().decode("utf-16-le", "replace"))
    return "\n".join(p.strip() for p in parts if p.strip())

def pdf_string(s):
    out = bytearray(); i = 0
    esc = {ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("b"): 8, ord("f"): 12, ord("("): 40, ord(")"): 41, ord("\\"): 92}
    while i < len(s):
        c = s[i]
        if c == 92 and i + 1 < len(s):
            n = s[i + 1]
            if n in esc: out.append(esc[n]); i += 2; continue
            m = re.match(rb"[0-7]{1,3}", s[i + 1:i + 4])
            if m: out.append(int(m.group(), 8) & 255); i += 1 + len(m.group()); continue
            i += 2; continue
        out.append(c); i += 1
    if out[:2] == b"\xfe\xff": return out[2:].decode("utf-16-be", "replace")
    return out.decode("latin-1")

PDF_TEXT_OPS = re.compile(rb"\(((?:\\.|[^\\()])*)\)\s*(?:Tj|'|\")|\[((?:\((?:\\.|[^\\()])*\)|[^\[\]()])*)\]\s*TJ|<([0-9A-Fa-f\s]+)>\s*Tj|(ET|T\*|Td|TD)\b", re.S)

def pdf_text(data):
    """Text from a PDF's page streams (simple fonts only), including streams in a damaged or cut-off file."""
    out = []; work = 0
    for m in re.finditer(rb"stream\r?\n", data):
        if work > 400_000_000: break                       # a hostile file can make each piece huge
        start = m.end(); end = data.find(b"endstream", start)
        raw = data[start:end if end > 0 else min(len(data), start + 20_000_000)]
        before = data[max(0, m.start() - 400):m.start()]; work += len(raw) + (len(data) - start if end < 0 else 0)
        if b"/FlateDecode" in before:
            d = zlib.decompressobj()
            try: raw = d.decompress(raw, 50_000_000)
            except zlib.error: continue
        elif b"/Filter" in before:
            continue
        work += len(raw)
        if b"BT" not in raw: continue
        line = []
        for t in PDF_TEXT_OPS.finditer(raw):
            if t.group(1) is not None: line.append(pdf_string(t.group(1)))
            elif t.group(2) is not None:
                line.append("".join(pdf_string(x) for x in re.findall(rb"\(((?:\\.|[^\\)])*)\)", t.group(2))))
            elif t.group(3) is not None:
                hx = re.sub(rb"\s", b"", t.group(3))
                try: line.append(bytes.fromhex(hx.decode()).decode("latin-1"))
                except ValueError: pass
            elif line:
                out.append("".join(line)); line = []
        if line: out.append("".join(line))
    text = "\n".join(x for x in out if x.strip())
    good = sum(c.isprintable() or c in "\n\t" for c in text)
    return text if text and good / len(text) > 0.85 else ""

def doc_text(path=None, data=None, limit=3_000_000):
    """Readable text of a document, even a damaged one. '' if none."""
    try:
        if data is None:
            with open(path, "rb") as f: data = f.read(limit)
    except OSError:
        return ""
    k = magic_kind(data[:65536]) or (os.path.splitext(path or "")[1].lower().lstrip("."))
    if k in ZIPDOCS:
        parts = []
        for e in zip_scan(data, limit_bytes=60_000_000):
            n = e["name"]
            if n.lower().endswith(".xml") and not SKIP_PARTS.search(n) and e["data"]:
                parts.append(xml_text(e["data"]) + ("" if e["complete"] else "\n[unreadable: the rest of this part was lost]"))
        return "\n".join(p for p in parts if p)
    if k == "pdf": return pdf_text(data)
    if k == "rtf":
        t = re.sub(rb"\\'[0-9a-f]{2}|\\[a-z]+-?\d* ?|[{}]", b"", data.decode("latin-1", "replace").encode("latin-1", "replace"))
        return t.decode("latin-1", "replace")
    if k in IMG or k in VIDEO or k in AUDIO: return ""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try: return data.decode("utf-16")
        except UnicodeDecodeError: pass
    return printable_text(data[:limit])

# ------------------------------------------------------------------------------------------------ ZIP family

def dos_time(t, d):
    try:
        dt = ((d >> 9) + 1980, (d >> 5) & 15, d & 31, t >> 11, (t >> 5) & 63, (t & 31) * 2)
        datetime.datetime(*dt); return dt
    except ValueError:
        return (1980, 1, 1, 0, 0, 0)

def zip_scan(mm, limit_bytes=1_500_000_000):
    """Walk a ZIP by its local file headers (ignores the central directory, which is what usually breaks).
    Each entry: name, data, complete (all data present), crc_ok, method, date_time."""
    entries = []; pos = 0; n = len(mm); total = 0
    while True:
        i = mm.find(b"PK\x03\x04", pos)
        if i < 0 or i + 30 > n: break
        ver, flag, meth, mt, md, crc, csz, usz, nl, xl = struct.unpack("<HHHHHIIIHH", mm[i + 4:i + 30])
        if not 0 < nl <= 1024 or meth not in (0, 8) or i + 30 + nl + xl > n:
            pos = i + 4; continue
        raw = mm[i + 30:i + 30 + nl]; extra = mm[i + 30 + nl:i + 30 + nl + xl]
        name = raw.decode("utf-8" if flag & 0x800 else "cp437", "replace")
        ds = i + 30 + nl + xl
        if csz == 0xFFFFFFFF or usz == 0xFFFFFFFF:          # zip64 sizes live in the extra field
            p = 0
            while p + 4 <= len(extra):
                hid, hl = struct.unpack("<HH", extra[p:p + 4])
                if hid == 1 and hl >= 16: usz, csz = struct.unpack("<QQ", extra[p + 4:p + 20]); break
                p += 4 + hl
        data = b""; complete = False; end = ds
        if meth == 8:
            # output is capped per call, so a small hostile entry can't expand to gigabytes in one step
            d = zlib.decompressobj(-15); out = bytearray(); p = ds; buf = b""; base = ds; got = 0
            try:
                while True:
                    if not buf:
                        if p >= n: break
                        buf = mm[p:p + (1 << 20)]; base = p; p += len(buf)
                    piece = d.decompress(buf, 1 << 24); out += piece; got += len(piece)
                    if d.eof: end = base + len(buf) - len(d.unused_data); complete = True; break
                    tail = d.unconsumed_tail; base += len(buf) - len(tail); buf = tail
                    if got > 400_000_000 or got + total > limit_bytes: break
                if not complete: end = n
            except zlib.error:
                end = ds + max(csz, 1)
            data = out
        else:
            if flag & 8 and csz == 0:
                nxt = [x for x in (mm.find(b"PK\x07\x08", ds), mm.find(b"PK\x03\x04", ds), mm.find(b"PK\x01\x02", ds)) if x >= 0]
                end = min(nxt) if nxt else n; complete = bool(nxt)
            else:
                end = ds + csz; complete = end <= n; end = min(end, n)
            data = mm[ds:end]
        if flag & 8 and complete:                       # data descriptor after the data holds the real CRC
            q = end + (4 if mm[end:end + 4] == b"PK\x07\x08" else 0)
            if q + 4 <= n: crc = struct.unpack("<I", mm[q:q + 4])[0]
        crc_ok = complete and (zlib.crc32(data) & 0xFFFFFFFF) == crc
        entries.append({"name": name, "data": data, "complete": complete, "crc_ok": crc_ok, "method": meth,
                        "date_time": dos_time(mt, md), "utf8": bool(flag & 0x800)})
        total += len(data)
        if total > limit_bytes: entries[-1]["stopped"] = True; break
        pos = end if complete and end > i else i + 4
    return entries

CT = {"word/document.xml": "wordprocessingml.document.main", "word/styles.xml": "wordprocessingml.styles",
      "word/settings.xml": "wordprocessingml.settings", "word/fontTable.xml": "wordprocessingml.fontTable",
      "word/webSettings.xml": "wordprocessingml.webSettings", "word/numbering.xml": "wordprocessingml.numbering",
      "word/footnotes.xml": "wordprocessingml.footnotes", "word/endnotes.xml": "wordprocessingml.endnotes",
      "word/comments.xml": "wordprocessingml.comments", "xl/workbook.xml": "spreadsheetml.sheet.main",
      "xl/styles.xml": "spreadsheetml.styles", "xl/sharedStrings.xml": "spreadsheetml.sharedStrings",
      "ppt/presentation.xml": "presentationml.presentation.main", "docProps/app.xml": "extended-properties"}
CT_PAT = [(r"word/header\d*\.xml", "wordprocessingml.header"), (r"word/footer\d*\.xml", "wordprocessingml.footer"),
          (r"xl/worksheets/sheet\d+\.xml", "spreadsheetml.worksheet"), (r"ppt/slides/slide\d+\.xml", "presentationml.slide"),
          (r"ppt/slideLayouts/slideLayout\d+\.xml", "presentationml.slideLayout"),
          (r"ppt/slideMasters/slideMaster\d+\.xml", "presentationml.slideMaster"), (r".*/theme/theme\d+\.xml", "theme")]

def content_types(names):
    """A fresh [Content_Types].xml for an Office file whose own one was lost."""
    o = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
         '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
         '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
         '<Default Extension="xml" ContentType="application/xml"/>']
    for ext, ct in (("png", "image/png"), ("jpeg", "image/jpeg"), ("jpg", "image/jpeg"), ("gif", "image/gif"),
                    ("emf", "image/x-emf"), ("wmf", "image/x-wmf")):
        o.append(f'<Default Extension="{ext}" ContentType="{ct}"/>')
    for n in names:
        t = CT.get(n) or next((v for p, v in CT_PAT if re.fullmatch(p, n)), None)
        if n == "docProps/core.xml":
            o.append('<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>')
        elif t:
            pre = "application/vnd.openxmlformats-officedocument."
            o.append(f'<Override PartName="/{html.escape(n)}" ContentType="{pre}{t}+xml"/>')
    o.append("</Types>")
    return "".join(o).encode()

def zip_ok(path):
    try:
        with zipfile.ZipFile(path) as z:
            return sum(i.file_size for i in z.infolist()) > 50 << 30 or z.testzip() is None      # not unpacked if it claims 50 GB
    except Exception:
        return False

def repair_zip(path, out_folder, stem, ext):
    """Rewrite a ZIP / DOCX / XLSX / PPTX / ODT from its surviving entries (zip -FF style). Returns (path, notes)."""
    f, mm = open_map(path)
    try:
        entries = zip_scan(mm)
    finally:
        if f: mm.close(); f.close()
    good = [e for e in entries if e["complete"] and e["crc_ok"]]
    bad = [e["name"] for e in entries if not (e["complete"] and e["crc_ok"])]
    # the readable start of each cut-off part is saved on its own: half a photo or half a text beats nothing
    parts = [e for e in entries if not e["complete"] and len(e["data"]) > 64 and not e["name"].endswith(("/", ".xml", ".rels"))]
    pdir = None
    for e in parts:
        pdir = pdir or os.path.join(out_folder, safe_name(f"{stem} (cut-off parts)"))
        nm = os.path.basename(e["name"]) or "part"; dest = unique_path(pdir, nm); d = e["data"]
        if d[:3] == b"\xff\xd8\xff" and not d.endswith(b"\xff\xd9"): d = d + b"\xff\xd9"
        with open(dest, "wb") as o: o.write(d)
    if not good:
        return (pdir, [f"no complete parts survived; the readable start of {len(parts)} part(s) was saved"]) if parts else (None, ["no complete parts survived"])
    seen = set(); out = unique_path(out_folder, f"{stem} (repaired){ext}")
    names = [e["name"] for e in good]
    is_ooxml = any(e["name"].startswith(("word/", "xl/", "ppt/")) for e in entries)
    with zipfile.ZipFile(out, "w") as z:
        if is_ooxml and "[Content_Types].xml" not in names:
            z.writestr("[Content_Types].xml", content_types(names), zipfile.ZIP_DEFLATED); seen.add("[Content_Types].xml")
        for e in good:
            if e["name"] in seen: continue
            seen.add(e["name"])
            zi = zipfile.ZipInfo(e["name"], e["date_time"])
            zi.compress_type = zipfile.ZIP_STORED if e["method"] == 0 else zipfile.ZIP_DEFLATED
            z.writestr(zi, e["data"])
    notes = [many(len(seen), "part") + " saved"]
    if entries[-1].get("stopped"): notes.append("this file is too big to go through completely here, so parts near its end are NOT in the copy; use 'Repair broken files' for all of it")
    if parts: notes.append(f"the readable start of {len(parts)} cut-off part(s) saved in '{os.path.basename(pdir)}'")
    if bad: notes.append(f"{len(bad)} damaged or cut-off part(s) left out: " + ", ".join(bad[:6]) + ("..." if len(bad) > 6 else ""))
    if is_ooxml and not any(n in seen for n in ("word/document.xml", "xl/workbook.xml", "ppt/presentation.xml")):
        notes.append("the main part of the document is damaged, so it may not open; use the salvaged text")
    return out, notes

# ------------------------------------------------------------------------------------------------------- JPEG

SOF = set(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}

def jpeg_parse(b, start=0):
    """Walk JPEG segments from SOI to the start of the picture data. None if the header is broken."""
    if b[start:start + 2] != b"\xff\xd8": return None
    p = start + 2; segs = []; n = len(b)
    while p + 4 <= n:
        if b[p] != 0xFF: return None
        m = b[p + 1]
        if m == 0xFF: p += 1; continue
        if m == 0x01 or 0xD0 <= m <= 0xD8: p += 2; continue
        if m == 0xD9: return None
        L = (b[p + 2] << 8) | b[p + 3]
        if L < 2 or p + 2 + L > n: return None
        segs.append((m, p, p + 2 + L))
        if m == 0xDA: return {"segs": segs, "data": p + 2 + L}
        p += 2 + L
    return None

def jpeg_ok(b):
    r = jpeg_parse(b)
    if not r: return False
    ms = {s[0] for s in r["segs"]}
    return bool(ms & SOF) and 0xDB in ms and b.rfind(b"\xff\xd9") > r["data"]

JFIF = b"\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"

def _segments_in(b, marker, limit):
    """Intact table segments (DQT/DHT/SOF) found anywhere in the first `limit` bytes of a damaged file."""
    out = []; p = 0; tag = bytes([0xFF, marker])
    while True:
        i = b.find(tag, p, limit)
        if i < 0 or i + 4 > len(b): return out
        L = (b[i + 2] << 8) | b[i + 3]; seg = b[i:i + 2 + L]
        ok = len(seg) == 2 + L and L >= 4
        if ok and marker == 0xDB: ok = (L - 2) % 65 == 0 or (L - 2) % 129 == 0
        if ok and marker == 0xC4: ok = L > 20 and seg[4] in (0, 1, 0x10, 0x11, 2, 3, 0x12, 0x13)
        if ok and marker in SOF: ok = L >= 11 and L == 8 + 3 * seg[9] and seg[4] == 8
        if ok and i + 2 + L + 1 < len(b) and b[i + 2 + L] != 0xFF: ok = False
        if ok: out.append(seg)
        p = i + 2

def repair_jpeg(b, ref=None):
    """Returns (fixed bytes, notes) or (None, reason). Never changes the input."""
    own = jpeg_parse(b)
    if own and {s[0] for s in own["segs"]} & SOF:
        if b.rfind(b"\xff\xd9") > own["data"]: return None, "the photo's structure is fine"
        return bytes(b) + b"\xff\xd9", ["the end of the photo was cut off: end marker added (the bottom may be grey)"]
    k = b.find(b"\xff\xd8\xff", 1, 65536)                    # junk in front of an intact photo
    if k > 0 and jpeg_ok(b[k:]): return bytes(b[k:]), [f"removed {k} damaged bytes in front of the photo"]
    if ref is None:
        return None, "the start of the photo is damaged; it can only be rebuilt with a healthy photo from the same camera (--reference)"
    r = jpeg_parse(ref)
    if not r: return None, "the reference photo is damaged too; pick another one from the same camera"
    segs = [ref[s:e] for m, s, e in r["segs"]]
    sof = next((x for x in segs if x[1] in SOF), None)
    if sof is None or len(sof) < 10 or len(sof) != 10 + 3 * sof[9]: return None, "the reference photo has no usable picture header; pick another one from the same camera"
    if sof[1] not in (0xC0, 0xC1):
        return None, "the reference is a progressive JPEG; header rebuilding only works for normal (baseline) photos"
    ncomp = sof[9]; sos_ref = segs[-1]
    # where the picture data starts in the damaged file: after its own start-of-scan marker if that survived
    cands = []
    for m in re.finditer(rb"\xff\xda", b[:min(len(b), 4_000_000)]):
        i = m.start()
        if i + 5 > len(b): break
        L = (b[i + 2] << 8) | b[i + 3]; ns = b[i + 4]
        if ns == ncomp and L == 6 + 2 * ns: cands.append(i + 2 + L)
    notes = []
    if cands:
        data_start = cands[-1]; notes.append("kept the photo's own picture data; rebuilt the header from the reference photo")
    else:
        z = 0
        while z < len(b) and b[z] in (0, 0xFF) and b[z] == b[0]: z += 1
        data_start = z if z > 64 else r["data"]
        notes.append("the start of the picture data was damaged too: the photo may be shifted or its colours off")
    own_dqt = _segments_in(b, 0xDB, data_start); own_dht = _segments_in(b, 0xC4, data_start)
    own_sof = [x for m in SOF for x in _segments_in(b, m, data_start)]
    hdr = [b"\xff\xd8", JFIF]
    if own_dqt: hdr += own_dqt; notes.append("used the photo's own quality tables")
    else: hdr += [x for x in segs if x[1] == 0xDB]
    if own_sof and own_sof[0][9] == ncomp: hdr.append(own_sof[0]); notes.append("used the photo's own size")
    else: hdr.append(sof)
    if own_dht: hdr += own_dht
    else: hdr += [x for x in segs if x[1] == 0xC4]
    hdr += [x for x in segs if x[1] == 0xDD]                 # restart interval
    hdr.append(sos_ref)
    body = bytes(b[data_start:])
    end = body.rfind(b"\xff\xd9")
    if end < 0: body += b"\xff\xd9"; notes.append("the end was cut off too (the bottom may be grey)")
    else: body = body[:end + 2]
    return b"".join(hdr) + body, notes

def find_reference_photo(damaged_path, exclude=()):
    """A healthy JPEG next to the damaged one (likely the same camera), closest in size."""
    folder = os.path.dirname(os.path.abspath(damaged_path)); size = os.path.getsize(damaged_path); best = None
    try: names = os.listdir(folder)
    except OSError: return None
    for n in names:
        p = os.path.join(folder, n)
        try:
            if os.path.splitext(n)[1].lower() not in (".jpg", ".jpeg") or p in exclude or os.path.samefile(p, damaged_path): continue
            with open(p, "rb") as f: head = f.read(2_000_000)
            r = jpeg_parse(head)
            if not r or not {s[0] for s in r["segs"]} & SOF: continue
            d = abs(os.path.getsize(p) - size)
            if best is None or d < best[0]: best = (d, p)
        except OSError:
            continue
    return best[1] if best else None

# ------------------------------------------------------------------------------------------------- MP4 / MOV

CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts", b"dinf", b"mvex"}

def top_atoms(mm):
    """Top-level atoms: list of (type, offset, size, header length). A broken atom ends the list with type '?'."""
    out = []; pos = 0; n = len(mm)
    while pos + 8 <= n:
        size, typ = struct.unpack(">I4s", mm[pos:pos + 8]); hl = 8
        if size == 1:
            if pos + 16 > n: break
            size = struct.unpack(">Q", mm[pos + 8:pos + 16])[0]; hl = 16
        elif size == 0:
            size = n - pos
        if size < hl or not re.fullmatch(rb"[a-zA-Z0-9 \xa9_-]{4}", typ):
            out.append((b"?", pos, n - pos, 0)); break
        out.append((typ, pos, size, hl)); pos += size
    return out

def boxes(b):
    out = []; p = 0
    while p + 8 <= len(b):
        size, typ = struct.unpack(">I4s", b[p:p + 8]); hl = 8
        if size == 1: size = struct.unpack(">Q", b[p + 8:p + 16])[0]; hl = 16
        elif size == 0: size = len(b) - p
        if size < hl or p + size > len(b): break
        body = b[p + hl:p + size]
        out.append([typ, boxes(body) if typ in CONTAINERS else body]); p += size
    return out

def unboxes(lst):
    out = []
    for typ, body in lst:
        body = unboxes(body) if isinstance(body, list) else body
        out.append(struct.pack(">I4s", 8 + len(body), typ) + body)
    return b"".join(out)

def child(lst, typ):
    return next((x for x in lst if x[0] == typ), None)

def track_kind(trak):
    mdia = child(trak[1], b"mdia")
    h = child(mdia[1], b"hdlr") if mdia else None
    return h[1][8:12] if h else b""

def video_info(moov_box):
    """From a reference moov: (video trak, nal length size, hevc?, timescale, frame delta) or None."""
    for t in moov_box[1]:
        if t[0] != b"trak" or track_kind(t) != b"vide": continue
        mdia = child(t[1], b"mdia"); mdhd = child(mdia[1], b"mdhd")[1]
        ts = struct.unpack(">I", mdhd[12:16] if mdhd[0] == 0 else mdhd[20:24])[0]
        stbl = child(child(mdia[1], b"minf")[1], b"stbl")[1]
        stsd = child(stbl, b"stsd")[1]
        i = stsd.find(b"avcC"); hevc = False
        if i >= 0: nl = (stsd[i + 8] & 3) + 1
        else:
            i = stsd.find(b"hvcC")
            if i < 0: return None
            hevc = True; nl = (stsd[i + 4 + 22] & 3) + 1
        stts = child(stbl, b"stts")[1]; cnt = struct.unpack(">I", stts[4:8])[0]; best = (0, 0)
        for k in range(min(cnt, 5000)):
            c, d = struct.unpack(">II", stts[8 + 8 * k:16 + 8 * k])
            if c > best[0]: best = (c, d)
        stsz = child(stbl, b"stsz")[1]; fixed, n = struct.unpack(">II", stsz[4:12])
        biggest = fixed or max(struct.unpack(">%dI" % min(n, 200000), stsz[12:12 + 4 * min(n, 200000)]) or (0,))
        return t, nl, hevc, ts, best[1] or max(1, ts // 30), max(65536, 4 * biggest)
    return None

class Bits:
    def __init__(self, b): self.b = b; self.i = 0
    def bit(self):
        v = (self.b[self.i >> 3] >> (7 - (self.i & 7))) & 1; self.i += 1; return v
    def ue(self):
        z = 0
        while self.bit() == 0:
            z += 1
            if z > 20: raise ValueError
        v = 0
        for _ in range(z): v = (v << 1) | self.bit()
        return (1 << z) - 1 + v

def slice_starts_picture(mm, p, hevc, t):
    """Is this a believable first slice of a picture? (checks the start of the slice header)"""
    try:
        if hevc:
            r = Bits(mm[p + 2:p + 10])
            if not r.bit(): return False
            if 16 <= t <= 23: r.bit()
            return r.ue() <= 3
        r = Bits(mm[p + 1:p + 9])
        return r.ue() == 0 and r.ue() <= 9 and r.ue() <= 3
    except (ValueError, IndexError):
        return False

def walk_video(mm, start, end, nl, hevc, maxu=4_000_000, budget_s=600):
    """Split raw video data into frames by following the codec's own length-prefixed units. Bytes that aren't
    video (sound, usually) are skipped by searching for the next run of valid video units.
    Returns (samples [(offset, size, keyframe)], skipped bytes)."""
    t0 = time.time()

    def unit(p):
        if p + nl + 3 > end: return None
        L = int.from_bytes(mm[p:p + nl], "big")
        if L < 2 or p + nl + L > end or L > maxu: return None
        h = mm[p + nl]
        if h & 0x80: return None
        if hevc:
            t = (h >> 1) & 0x3F; h2 = mm[p + nl + 1]
            if (h & 1) or (h2 >> 3) or not (h2 & 7) or t > 40 or 10 <= t <= 15 or 22 <= t <= 31: return None
            first = bool(mm[p + nl + 2] & 0x80) if t < 32 else None
            return L, t, first, t < 32, 16 <= t <= 21, t in (32, 33, 34, 35, 39)
        t = h & 0x1F; ref = (h >> 5) & 3
        if t not in (1, 5, 6, 7, 8, 9, 10, 11, 12): return None
        if (t in (5, 7, 8) and ref == 0) or (t in (6, 9, 10, 11, 12) and ref != 0): return None
        first = bool(mm[p + nl + 1] & 0x80) if t in (1, 5) else None
        return L, t, first, t in (1, 5), t == 5, t in (6, 7, 8, 9)

    def chain(p, k=2):
        """A believable place for frames to start again after sound data."""
        u = unit(p)
        if not u: return False
        if u[3]: return bool(u[2]) and slice_starts_picture(mm, p + nl, hevc, u[1])
        q = p
        for _ in range(k):
            u = unit(q)
            if not u: return False
            q += nl + u[0]
            if q == end: return True
        return True

    samples = []; skipped = 0; p = start; cur = None   # cur = [start, has picture, keyframe]
    while p < end:
        u = unit(p)
        if u is None or (cur is None and not chain(p)):
            if cur and cur[1]: samples.append((cur[0], p - cur[0], cur[2]))
            cur = None; q = p + 1; lim = min(end, p + 4_000_000)
            while q < lim and not chain(q): q += 1
            if q >= lim:                                   # nothing in this stretch: keep looking further on
                skipped += lim - p; p = lim
                if time.time() - t0 > budget_s: skipped += end - p; break
                continue
            skipped += q - p; p = q; continue
        L, t, first, vcl, key, starter = u
        if cur and cur[1] and (starter or (vcl and first)):
            samples.append((cur[0], p - cur[0], cur[2])); cur = None
        if cur is None: cur = [p, False, False]
        if vcl: cur[1] = True; cur[2] = cur[2] or key
        p += nl + L
    if cur and cur[1]: samples.append((cur[0], p - cur[0], cur[2]))
    return samples, skipped

def fullbox_times(body, kind):
    """Patch duration in mvhd/mdhd/tkhd (version 0 or 1). kind: 'mvhd'|'mdhd'|'tkhd'. Returns (timescale offset, duration offset, 4|8)."""
    v = body[0]
    if kind == b"tkhd": return None, (20 if v == 0 else 28), (4 if v == 0 else 8)
    return (12 if v == 0 else 20), (16 if v == 0 else 24), (4 if v == 0 else 8)

def set_duration(body, kind, dur):
    _, off, w = fullbox_times(body, kind)
    if w == 4: dur = min(dur, 0xFFFFFFFF)
    return body[:off] + dur.to_bytes(w, "big") + body[off + w:]

def build_moov(ref_moov, samples, shift):
    info = video_info(ref_moov)
    trak, nl, hevc, ts, delta, _ = info
    moov = [list(x) for x in ref_moov[1] if x[0] in (b"mvhd", b"trak") and (x[0] != b"trak" or x is trak)]
    trak = child(moov, b"trak")
    mvhd = child(moov, b"mvhd"); mts = struct.unpack(">I", mvhd[1][12:16] if mvhd[1][0] == 0 else mvhd[1][20:24])[0]
    n = len(samples); dur = n * delta; mdur = dur * mts // max(ts, 1)
    mvhd[1] = set_duration(mvhd[1], b"mvhd", mdur)
    tchildren = [list(x) for x in trak[1] if x[0] in (b"tkhd", b"mdia")]
    tk = child(tchildren, b"tkhd"); tk[1] = set_duration(tk[1], b"tkhd", mdur)
    mdia = child(tchildren, b"mdia"); mdia[1] = [list(x) for x in mdia[1]]
    mdhd = child(mdia[1], b"mdhd"); mdhd[1] = set_duration(mdhd[1], b"mdhd", dur)
    minf = child(mdia[1], b"minf"); minf[1] = [list(x) for x in minf[1]]
    stbl = child(minf[1], b"stbl")
    stsd = child(stbl[1], b"stsd")
    offs = [o + shift for o, s, k in samples]; big = offs and max(offs) > 0xFFFFFFFF
    new = [stsd,
           [b"stts", struct.pack(">II", 0, 1) + struct.pack(">II", n, delta)],
           [b"stsc", struct.pack(">II", 0, 1) + struct.pack(">III", 1, 1, 1)],
           [b"stsz", struct.pack(">III", 0, 0, n) + b"".join(struct.pack(">I", s) for o, s, k in samples)],
           [b"co64" if big else b"stco", struct.pack(">II", 0, n) +
            b"".join(struct.pack(">Q" if big else ">I", o) for o in offs)]]
    keys = [i + 1 for i, (o, s, k) in enumerate(samples) if k]
    if keys and len(keys) < n: new.append([b"stss", struct.pack(">II", 0, len(keys)) + b"".join(struct.pack(">I", k) for k in keys)])
    stbl[1] = new
    trak[1] = tchildren
    return [b"moov", moov]

def stco_max(moov_box, file_size):
    """Largest sample end any track points at (to spot a cut-off file whose index is still there)."""
    worst = 0
    for t in moov_box[1]:
        if t[0] != b"trak": continue
        try:
            stbl = child(child(child(t[1], b"mdia")[1], b"minf")[1], b"stbl")[1]
            co = child(stbl, b"stco") or child(stbl, b"co64"); w = 4 if co[0] == b"stco" else 8
            cnt = struct.unpack(">I", co[1][4:8])[0]
            if cnt: worst = max(worst, int.from_bytes(co[1][8 + w * (cnt - 1):8 + w * cnt], "big"))
        except (TypeError, IndexError, struct.error):
            continue
    return worst

def repair_mp4(path, ref_path, out_folder, stem, ext):
    f, mm = open_map(path)
    try:
        n = len(mm); atoms = top_atoms(mm); types = [a[0] for a in atoms]
        moov = mdat = None
        for a in atoms:
            if a[0] == b"moov" and a[1] + a[2] <= n: moov = [b"moov", boxes(mm[a[1] + a[3]:a[1] + a[2]])]
            if a[0] == b"mdat": mdat = a
        if mdat is None:                                       # header area overwritten: look for the tag
            i = mm.find(b"mdat", 0, min(n, 1 << 20))
            if i >= 4: mdat = (b"mdat", i - 4, n - (i - 4), 8)
        if mdat is None: return None, ["no video data (mdat) found in this file"]
        ftyp = next((mm[a[1]:a[1] + a[2]] for a in atoms if a[0] == b"ftyp" and a[2] < 4096), None)
        ok = moov and mdat and b"?" not in types and stco_max(moov, n) < n
        if ok: return None, ["the video's structure is fine"]
        if moov and mdat and stco_max(moov, n) < n and b"?" in types:
            last = atoms[-2] if len(atoms) > 1 else atoms[0]
            out = unique_path(out_folder, f"{stem} (repaired){ext}")
            with open(out, "wb") as o:
                for p in range(0, last[1] + last[2], 8 << 20): o.write(mm[p:min(last[1] + last[2], p + (8 << 20))])
            return out, ["removed damaged bytes after the end of the video"]
        ref_moov = None; notes = []
        if ref_path:
            rf, rm = open_map(ref_path)
            try:
                for a in top_atoms(rm):
                    if a[0] == b"moov": ref_moov = [b"moov", boxes(rm[a[1] + a[3]:a[1] + a[2]])]
                ref_ftyp = next((rm[a[1]:a[1] + a[2]] for a in top_atoms(rm) if a[0] == b"ftyp"), None)
            finally:
                if rf: rm.close(); rf.close()
            if not ref_moov: return None, ["the reference video has no index either; pick a video that plays"]
            ftyp = ftyp or ref_ftyp
        elif moov:
            ref_moov = moov; notes.append("used the video's own settings")
        else:
            return None, ["the video's index (moov) is missing; give a video that plays, recorded on the same phone or "
                          "camera with the same settings, with --reference"]
        try: info = video_info(ref_moov)
        except (TypeError, IndexError, ValueError, struct.error):
            return None, ["the reference video's settings couldn't be read; pick another video that plays, from the same phone or camera"]
        if not info: return None, ["the reference video isn't H.264 or HEVC, which is all this repair understands"]
        _, nl, hevc, ts, delta, maxu = info
        # the frames run from the mdat header to the index (if one follows) or the end of the file: a cut-off
        # recording often has a wrong mdat size, so the size field isn't trusted
        ds = mdat[1] + mdat[3]; de = n
        for a in atoms:
            if a[0] == b"moov" and a[1] > mdat[1]: de = a[1]
        say("  Finding the video frames (this can take a few minutes for a long video)...")
        samples, skipped = walk_video(mm, ds, de, nl, hevc, maxu)
        if len(samples) < 2: return None, ["couldn't find video frames that match the reference video's format"]
        ftyp = bytes(ftyp or b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2")
        payload = de - ds; big = payload + 16 > 0xFFFFFFFF
        hdr = (struct.pack(">I4sQ", 1, b"mdat", payload + 16) if big else struct.pack(">I4s", payload + 8, b"mdat"))
        shift = len(ftyp) + len(hdr) - ds
        try: new_moov = unboxes([build_moov(ref_moov, samples, shift)])
        except (TypeError, IndexError, ValueError, struct.error, OverflowError):
            return None, ["the reference video's settings couldn't be used; pick another video that plays, from the same phone or camera"]
        out = unique_path(out_folder, f"{stem} (repaired){ext}")
        with open(out, "wb") as o:
            o.write(ftyp); o.write(hdr); p = ds
            while p < de:
                o.write(mm[p:min(de, p + (8 << 20))]); p += 8 << 20
            o.write(new_moov)
        secs = len(samples) * delta / max(ts, 1)
        notes.append(f"rebuilt the index: {len(samples)} frames, about {secs:.0f} seconds of picture")
        if skipped > payload * 0.02: notes.append("the sound couldn't be rebuilt, so the repaired video is silent")
        notes.append("if the picture stutters, the camera used reordered frames; the frames themselves are all there")
        return out, notes
    finally:
        if f: mm.close(); f.close()

def mp4_ok(path):
    try:
        f, mm = open_map(path)
        try:
            atoms = top_atoms(mm); t = [a[0] for a in atoms]
            if b"?" in t or b"moov" not in t or b"mdat" not in t: return False
            a = next(a for a in atoms if a[0] == b"moov")
            return stco_max([b"moov", boxes(mm[a[1] + a[3]:a[1] + a[2]])], len(mm)) < len(mm)
        finally:
            if f: mm.close(); f.close()
    except Exception:
        return False

# -------------------------------------------------------------------------------------------------------- PDF

OBJ_RE = re.compile(rb"(?<![0-9])(\d{1,7})[ \t\r\n\f\x00]+(\d{1,5})[ \t\r\n\f\x00]+obj(?![a-zA-Z])")

def pdf_ok(b):
    i = b.rfind(b"startxref", max(0, len(b) - 4096))
    if i < 0: return False
    m = re.match(rb"startxref\s+(\d+)", b[i:i + 40])
    if not m: return False
    off = int(m.group(1))
    if off >= len(b): return False
    if b[off:off + 4] == b"xref":
        m2 = re.match(rb"xref\s+(\d+)\s+(\d+)\s+", b[off:off + 64])
        if not m2: return False
        base = off + m2.end(); cnt = int(m2.group(2))
        for k in range(min(cnt, 20)):
            e = b[base + 20 * k:base + 20 * k + 18]
            if e.endswith(b"n"):
                if not e[:10].isdigit(): return False
                if not OBJ_RE.match(b[int(e[:10]):int(e[:10]) + 30]): return False
        return True
    return bool(OBJ_RE.match(b[off:off + 40]))

def repair_pdf(path, out_folder, stem):
    f, mm = open_map(path)
    try:
        objs = {}; last_end = 0; stms = []
        # one pass each over object starts and ends (a damaged file can hold millions of either)
        starts = list(OBJ_RE.finditer(mm)); ends = [x.start() for x in re.finditer(rb"endobj", mm)]
        for idx, m in enumerate(starts):
            k = bisect.bisect_left(ends, m.end())
            if k >= len(ends): break
            e = ends[k]
            if idx + 1 < len(starts) and starts[idx + 1].start() < e: continue   # cut off: another object starts before it ends
            num, gen = int(m.group(1)), int(m.group(2))
            objs[num] = (m.start(), gen); last_end = max(last_end, e + 6)
            head = mm[m.end():min(e, m.end() + 600)]
            if b"/ObjStm" in head: stms.append((num, m.end(), e))
        if not objs: return None, ["no PDF objects survived"]
        compressed = {}; catalog = None
        for num, s, e in stms:
            body = mm[s:e]; dm = re.search(rb"stream\r?\n", body)
            if not dm: continue
            dic = body[:dm.start()]; raw = body[dm.end():body.rfind(b"endstream")]
            if b"/FlateDecode" in dic:
                try: raw = zlib.decompressobj().decompress(raw, 100_000_000)
                except zlib.error: continue
            nm = re.search(rb"/N\s+(\d+)", dic); fm = re.search(rb"/First\s+(\d+)", dic)
            if not nm or not fm: continue
            nums = re.findall(rb"\d+", raw[:int(fm.group(1))])
            first = int(fm.group(1)); pairs = [(int(nums[2 * k]), int(nums[2 * k + 1])) for k in range(min(int(nm.group(1)), len(nums) // 2))]
            for idx, (on, oo) in enumerate(pairs):
                if on not in objs: compressed.setdefault(on, (num, idx))
                if catalog is None:
                    end = pairs[idx + 1][1] if idx + 1 < len(pairs) else len(raw) - first
                    if re.search(rb"/Type\s*/Catalog", raw[first + oo:first + end]): catalog = (on, 0)
        root = info = enc = ids = None
        for m in re.finditer(rb"(?:trailer\s*<<|/Type\s*/XRef)", mm):
            seg = mm[m.start():m.start() + 2000]
            r = re.search(rb"/Root\s+(\d+)\s+(\d+)\s+R", seg)
            if r and (int(r.group(1)) in objs or int(r.group(1)) in compressed): root = (int(r.group(1)), int(r.group(2)))
            i2 = re.search(rb"/Info\s+(\d+)\s+(\d+)\s+R", seg)
            if i2 and int(i2.group(1)) in objs: info = (int(i2.group(1)), int(i2.group(2)))
            e2 = re.search(rb"/Encrypt\s+(\d+\s+\d+\s+R)", seg)
            if e2: enc = e2.group(1)
            d2 = re.search(rb"/ID\s*(\[[^\]]{0,300}\])", seg)
            if d2: ids = d2.group(1)
        if root is None:
            for num, (s, g) in sorted(objs.items(), key=lambda x: x[1][0]):
                if re.search(rb"/Type\s*/Catalog", mm[s:s + 2000].split(b"endobj")[0]): root = (num, g)
            root = root or catalog
        if root is None: return None, ["the PDF's table of contents (catalog) is gone, so it can't be rebuilt; use the salvaged text"]
        start = mm.find(b"%PDF-", 0, 1024)
        prefix = b"" if start >= 0 else b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"
        shift = len(prefix); body = mm[:last_end]
        size = max(list(objs) + list(compressed)) + 1
        out = unique_path(out_folder, f"{stem} (repaired).pdf")
        extra = b"" + (b" /Info %d %d R" % info if info else b"") + (b" /Encrypt " + enc if enc else b"") + (b" /ID " + ids if ids else b"")
        with open(out, "wb") as o:
            o.write(prefix); o.write(body); o.write(b"\n")
            xoff = shift + len(body) + 1
            if not compressed:
                rows = [b"xref\n0 %d\n0000000000 65535 f \n" % size]
                for k in range(1, size):
                    rows.append(b"%010d %05d n \n" % (objs[k][0] + shift, objs[k][1]) if k in objs else b"0000000000 00000 f \n")
                rows.append(b"trailer\n<< /Size %d /Root %d %d R%s >>\nstartxref\n%d\n%%%%EOF\n" % (size, root[0], root[1], extra, xoff))
                o.write(b"".join(rows))
            else:
                me = size; size += 1; ent = []
                for k in range(size):
                    if k == 0: ent.append(struct.pack(">BIH", 0, 0, 65535))
                    elif k == me: ent.append(struct.pack(">BIH", 1, xoff, 0))
                    elif k in objs: ent.append(struct.pack(">BIH", 1, objs[k][0] + shift, min(objs[k][1], 65535)))
                    elif k in compressed: ent.append(struct.pack(">BIH", 2, compressed[k][0], compressed[k][1]))
                    else: ent.append(struct.pack(">BIH", 0, 0, 0))
                data = zlib.compress(b"".join(ent))
                o.write(b"%d 0 obj\n<< /Type /XRef /Size %d /W [1 4 2] /Root %d %d R%s /Filter /FlateDecode /Length %d >>\nstream\n"
                        % (me, size, root[0], root[1], extra, len(data)))
                o.write(data + b"\nendstream\nendobj\nstartxref\n%d\n%%%%EOF\n" % xoff)
        notes = [f"rebuilt the PDF's index from {len(objs) + len(compressed)} surviving objects"]
        if last_end < len(mm) - 64 and b"%%EOF" not in mm[max(last_end, len(mm) - 1024):]: notes.append("the end of the file was damaged or cut off; pages stored there may be blank")
        return out, notes
    finally:
        if f: mm.close(); f.close()

# --------------------------------------------------------------------------------------------- images and AI fill

def png_write(path, w, h, rgb, text=None):
    raw = bytearray(); row = w * 3
    for y in range(h): raw.append(0); raw += rgb[y * row:(y + 1) * row]
    def chunk(t, d): return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    out = [b"\x89PNG\r\n\x1a\n", chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))]
    for k, v in (text or {}).items(): out.append(chunk(b"tEXt", k.encode("latin-1") + b"\0" + v.encode("latin-1", "replace")))
    out += [chunk(b"IDAT", zlib.compress(bytes(raw), 6)), chunk(b"IEND", b"")]
    with open(path, "wb") as f: f.write(b"".join(out))

def png_chunks(data):
    p = 8
    while p + 12 <= len(data):
        L = struct.unpack(">I", data[p:p + 4])[0]; t = data[p + 4:p + 8]
        if p + 12 + L > len(data): return
        yield t, data[p + 8:p + 8 + L]; p += 12 + L
        if t == b"IEND": return

MAX_SIDE = 30000; MAX_PIXELS = 60_000_000          # bigger pictures than this are refused, not decoded

def good_image(r):
    """A decoded picture whose size and pixel data agree (a hostile file could claim anything)."""
    if not r: return None
    w, h, px = r
    return r if 0 < w <= MAX_SIDE and 0 < h <= MAX_SIDE and w * h <= MAX_PIXELS and len(px) == w * h * 3 else None

def png_read(data):
    """Decode a non-interlaced 8-bit PNG to (w, h, RGB bytearray). None if unsupported."""
    ihdr = None; idat = []; pal = None
    for t, d in png_chunks(data):
        if t == b"IHDR": ihdr = struct.unpack(">IIBBBBB", d)
        elif t == b"IDAT": idat.append(d)
        elif t == b"PLTE": pal = d
    if not ihdr: return None
    w, h, depth, ct, _, _, inter = ihdr
    if depth != 8 or inter or ct not in (0, 2, 3, 4, 6): return None
    if not 0 < w <= MAX_SIDE or not 0 < h <= MAX_SIDE or w * h > MAX_PIXELS: return None
    bpp = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ct]
    try: raw = zlib.decompressobj().decompress(b"".join(idat), h * (w * bpp + 1))
    except zlib.error: return None
    stride = w * bpp; prev = bytearray(stride); out = bytearray()
    for y in range(h):
        base = y * (stride + 1)
        if base + 1 + stride > len(raw): break
        ft = raw[base]; line = bytearray(raw[base + 1:base + 1 + stride])
        if ft == 1:
            for i in range(bpp, stride): line[i] = (line[i] + line[i - bpp]) & 255
        elif ft == 2:
            for i in range(stride): line[i] = (line[i] + prev[i]) & 255
        elif ft == 3:
            for i in range(stride): line[i] = (line[i] + ((line[i - bpp] if i >= bpp else 0) + prev[i]) // 2) & 255
        elif ft == 4:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0; b = prev[i]; c = prev[i - bpp] if i >= bpp else 0
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        out += line; prev = line
    h = len(out) // stride if stride else 0
    if ct == 2: rgb = out
    elif ct == 6: rgb = bytearray(w * h * 3); rgb[0::3] = out[0::4]; rgb[1::3] = out[1::4]; rgb[2::3] = out[2::4]
    elif ct in (0, 4):
        g = out if ct == 0 else out[0::2]; rgb = bytearray(len(g) * 3); rgb[0::3] = g; rgb[1::3] = g; rgb[2::3] = g
    else:
        if not pal: return None
        rgb = bytearray(); [rgb.extend(pal[3 * i:3 * i + 3]) for i in out]
    return w, h, rgb

def bmp_read(data):
    if data[:2] != b"BM": return None
    off = struct.unpack("<I", data[10:14])[0]; w, h = struct.unpack("<ii", data[18:26]); bpp = struct.unpack("<H", data[28:30])[0]
    if bpp not in (24, 32): return None
    top_down = h < 0; h = abs(h); B = bpp // 8; stride = (w * B + 3) & ~3
    if not 0 < w <= MAX_SIDE or not 0 < h <= MAX_SIDE or w * h > MAX_PIXELS or off + stride * h > len(data): return None
    rgb = bytearray(w * h * 3)
    for y in range(h):
        src = data[off + y * stride:off + y * stride + w * B]; dy = y if top_down else h - 1 - y
        row = rgb[dy * w * 3:(dy + 1) * w * 3]
        row[0::3] = src[2::B]; row[1::3] = src[1::B]; row[2::3] = src[0::B]
        rgb[dy * w * 3:(dy + 1) * w * 3] = row
    return w, h, rgb

def ppm_read(data):
    m = re.match(rb"P6\s+(?:#[^\n]*\s+)*(\d+)\s+(\d+)\s+(\d+)\s", data)
    if not m or int(m.group(3)) != 255: return None
    if len(data) - m.end() < int(m.group(1)) * int(m.group(2)) * 3: return None
    w, h = int(m.group(1)), int(m.group(2))
    return w, h, bytearray(data[m.end():m.end() + w * h * 3])

def load_image(path, work):
    """Decode a picture to RGB. PNG/BMP/PPM natively; JPEG and others via the system's own converter."""
    with open(path, "rb") as f: data = f.read()
    for fn in (png_read if data.startswith(b"\x89PNG") else None, bmp_read if data.startswith(b"BM") else None,
               ppm_read if data.startswith(b"P6") else None):
        if fn:
            try: r = good_image(fn(data))
            except (struct.error, ValueError, IndexError, KeyError, MemoryError): r = None
            if r: return r
    os.makedirs(work, exist_ok=True); tmp = os.path.join(work, "decode")
    try:
        from PIL import Image                                         # optional, used if the computer has it
        im = Image.open(path)
        if im.size[0] * im.size[1] <= MAX_PIXELS:
            im = im.convert("RGB"); return im.size[0], im.size[1], bytearray(im.tobytes())
    except Exception:
        pass
    tries = []
    # file names go to the converters as separate arguments (never as command text), and a name starting
    # with "-" is made absolute so a tool can't read it as an option
    path = os.path.abspath(path)
    if OS == "Darwin": tries.append((["sips", "-s", "format", "bmp", path, "--out", tmp + ".bmp"], tmp + ".bmp", None))
    if OS == "Windows":
        # paths travel in environment variables: with -Command, extra arguments would become part of the script
        ps = ("Add-Type -AssemblyName System.Drawing; $i=[System.Drawing.Image]::FromFile($env:UNBRICK_IMG_IN); "
              "$i.Save($env:UNBRICK_IMG_OUT,[System.Drawing.Imaging.ImageFormat]::Bmp); $i.Dispose()")
        tries.append((["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], tmp + ".bmp",
                      {"UNBRICK_IMG_IN": path, "UNBRICK_IMG_OUT": tmp + ".bmp"}))
    for tool, args in (("djpeg", ["-outfile", tmp + ".ppm", path]), ("magick", [path, tmp + ".ppm"]),
                       ("convert", [path, tmp + ".ppm"]), ("ffmpeg", ["-y", "-v", "quiet", "-i", "file:" + path, "-frames:v", "1", tmp + ".ppm"])):
        if shutil.which(tool) and not (tool == "convert" and OS == "Windows"):    # Windows' convert.exe converts disks, not pictures
            tries.append(([tool] + args, tmp + ".ppm", None))
    for cmd, out, env in tries:
        run(cmd, timeout=300, env=env)
        try:
            with open(out, "rb") as f: d = f.read()
            os.remove(out)
            r = good_image(bmp_read(d) or ppm_read(d))
            if r: return r
        except (OSError, struct.error, ValueError, IndexError, MemoryError):
            continue
    return None

def find_damage(w, h, px):
    """Mark what a damaged JPEG looks like when opened: flat rows at the bottom (picture data ran out) and
    8x8 blocks of plain grey (unreadable blocks)."""
    mask = bytearray(w * h); row = w * 3; rows = 0
    for y in range(h - 1, -1, -1):
        r = px[y * row:(y + 1) * row]
        if max(r) - min(r) <= 3: rows += 1
        else: break
    flat = 128
    if rows >= max(2, h // 60):
        flat = px[(h - 1) * row]
        for y in range(max(0, h - rows - 2), h): mask[y * w:(y + 1) * w] = b"\x01" * w   # 2 more: the blurred edge
    grey = bytes(range(max(0, flat - 3), min(256, flat + 4)))
    blocks = []
    for by in range(0, h - 7, 8):
        for bx in range(0, w - 7, 8):
            if all(not px[(by + k) * row + bx * 3:(by + k) * row + bx * 3 + 24].translate(None, grey) for k in range(8)):
                blocks.append((bx, by))
    for bx, by in blocks:     # the whole 16x16 unit the decoder works in (colour bleeds into its other half), plus 2 pixels
        bx -= bx % 16; by -= by % 16
        x0, x1 = max(0, bx - 2), min(w, bx + 18)
        for y in range(max(0, by - 2), min(h, by + 18)): mask[y * w + x0:y * w + x1] = b"\x01" * (x1 - x0)
    return mask

def inpaint(w, h, px, mask):
    """Fill masked pixels from their surroundings: layer by layer from the edge inwards, then smooth."""
    known = bytearray(mask.translate(bytes([1, 0]) + bytes(254)))
    todo = [i for i in range(w * h) if mask[i]]
    if not todo: return 0
    def nbrs(i):
        x = i % w; y = i // w
        for dy in (-1, 0, 1):
            yy = y + dy
            if 0 <= yy < h:
                for dx in (-1, 0, 1):
                    xx = x + dx
                    if (dx or dy) and 0 <= xx < w: yield yy * w + xx
    front = [i for i in todo if any(known[j] for j in nbrs(i))]
    while front:
        upd = []
        for i in front:
            r = g = b = c = 0
            for j in nbrs(i):
                if known[j]:
                    k = 3 * j; wt = 3 if (j - i) in (1, -1, w, -w) else 1      # straight neighbours count more
                    r += wt * px[k]; g += wt * px[k + 1]; b += wt * px[k + 2]; c += wt
            if c: upd.append((i, r // c, g // c, b // c))
        nxt = set()
        for i, r, g, b in upd:
            k = 3 * i; px[k] = r; px[k + 1] = g; px[k + 2] = b; known[i] = 1
        for i, _, _, _ in upd:
            for j in nbrs(i):
                if not known[j]: nxt.add(j)
        front = list(nxt)
    for _ in range(max(1, min(4, 3_000_000 // len(todo)))):
        for i in todo:
            x = i % w; s = [0, 0, 0]; c = 0
            for j in (i - 1 if x > 0 else -1, i + 1 if x < w - 1 else -1, i - w, i + w):
                if 0 <= j < w * h:
                    k = 3 * j; s[0] += px[k]; s[1] += px[k + 1]; s[2] += px[k + 2]; c += 1
            k = 3 * i; px[k] = s[0] // c; px[k + 1] = s[1] // c; px[k + 2] = s[2] // c
    return len(todo)

LABEL = "RECONSTRUCTED, NOT ORIGINAL: part of this picture was filled in by a computer guess (Unbrick Deep Recovery)."

def reconstruct_image(path, out_folder, stem, work, region=None):
    img = load_image(path, work)
    if not img:
        return None, "this computer can't open that picture to fill it in (on Linux, install libjpeg-turbo-progs or run it on a Mac or Windows PC)"
    w, h, px = img
    mask = bytearray(w * h)
    if region:
        x0, y0, rw, rh = region
        for y in range(max(0, y0), min(h, y0 + rh)):
            a, b2 = max(0, x0), min(w, x0 + rw)
            if b2 > a: mask[y * w + a:y * w + b2] = b"\x01" * (b2 - a)
    else:
        mask = find_damage(w, h, px)
    n = sum(mask)
    if not n: return None, "no damaged area found; to fill a part yourself give --region X,Y,WIDTH,HEIGHT in pixels"
    if n > w * h * 0.6: return None, "most of the picture is missing, too much to fill with a believable guess"
    say(f"  Filling {n * 100 // (w * h)}% of the picture from its surroundings...")
    inpaint(w, h, px, mask)
    out = unique_path(out_folder, f"{stem} (reconstructed, not original).png")
    png_write(out, w, h, px, {"Description": LABEL, "Comment": f"{n * 100 // (w * h)}% of the pixels were guessed"})
    return out, f"{n * 100 // (w * h)}% of the picture was guessed from the area around it"

def ai_text_suggest(stick, text, out_folder, stem, work):
    """Optional: the stick's offline AI suggests what the unreadable parts of a document may have said.
    Saved separately and labelled; the salvaged text itself is never changed."""
    exe = None
    for name in ("llama-completion", "llama-cli"):
        exe = exe or shutil.which(name) or next(iter(glob.glob(os.path.join(stick, "Tools", "AI", "**", name + "*"), recursive=True)), None)
    models = sorted(glob.glob(os.path.join(stick, "Tools", "AI", "*.gguf")), key=os.path.getsize, reverse=True)
    if not exe or not models: return None, "the offline AI isn't set up on this stick, so no text was suggested"
    os.makedirs(work, exist_ok=True); pf = os.path.join(work, "prompt.txt")
    with open(pf, "w", encoding="utf-8") as f:
        f.write("Below is text recovered from a damaged document. Gaps are marked [unreadable]. For each gap, suggest "
                "in one or two sentences what it probably said, numbered in order. Do not rewrite the rest.\n\n" + text[:6000] + "\n\nSuggestions:\n")
    for extra in (["-no-cnv"], []):
        rc, out = run([exe, "-m", models[0], "-f", pf, "-n", "400", "--temp", "0.3", "--no-display-prompt"] + extra, timeout=600)
        if rc == 0 and out.strip(): break
    else:
        return None, "the offline AI didn't answer, so no text was suggested"
    dest = unique_path(out_folder, f"{stem} (AI suggestion for missing text, not original).txt")
    with open(dest, "w", encoding="utf-8") as f:
        f.write("WRITTEN BY AI, NOT RECOVERED. These are guesses about what the unreadable parts of your document "
                "said. Nothing here came from your file.\n\n" + out.strip() + "\n")
    return dest, "the offline AI suggested text for the unreadable parts (a guess, saved separately)"

# -------------------------------------------------------------------------------------------- swap / memory carving

def carve_one(f, at, kind, total):
    """Cut one file that starts at `at`. Returns bytes or None if it doesn't check out."""
    f.seek(at)
    if kind == "jpg":
        b = f.read(15_000_000); r = jpeg_parse(b)
        if not r or not {s[0] for s in r["segs"]} & SOF: return None
        e = b.find(b"\xff\xd9", r["data"])
        return b[:e + 2] if e > 0 and e + 2 > 2048 else None
    if kind == "png":
        b = f.read(20_000_000); p = 8
        while p + 12 <= len(b):
            L = struct.unpack(">I", b[p:p + 4])[0]; t = b[p + 4:p + 8]
            if p + 12 + L > len(b) or zlib.crc32(b[p + 4:p + 8 + L]) & 0xFFFFFFFF != struct.unpack(">I", b[p + 8 + L:p + 12 + L])[0]: return None
            p += 12 + L
            if t == b"IEND": return b[:p]
        return None
    if kind == "pdf":
        b = f.read(30_000_000); e = b.find(b"%%EOF")
        return b[:e + 5] if e > 0 and OBJ_RE.search(b, 0, e) else None
    if kind == "zip":
        b = f.read(50_000_000); e = b.find(b"PK\x05\x06")
        if e < 0 or e + 22 > len(b): return None
        b = b[:e + 22 + struct.unpack("<H", b[e + 20:e + 22])[0]]
        try:
            with zipfile.ZipFile(io.BytesIO(b)) as z: return b if z.testzip() is None else None
        except Exception:
            return None
    return None

SIGS = [(b"\xff\xd8\xff", "jpg"), (b"\x89PNG\r\n\x1a\n", "png"), (b"%PDF-", "pdf"), (b"PK\x03\x04", "zip")]
PRINT = bytes(range(0x20, 0x7F)) + b"\t\n\r"

def expand_text(buf, i, step):
    """Grow a readable run of text around position i (step 1 = plain text, 2 = UTF-16)."""
    ok = set(PRINT) | (set(range(0x80, 0xF5)) if step == 1 else set(range(0xA0, 0x100))); lo = i; hi = i      # letters with accents too
    while lo - step >= 0 and buf[lo - step] in ok and (step == 1 or buf[lo - step + 1] == 0) and i - lo < 3000: lo -= step
    while hi + step <= len(buf) and buf[hi] in ok and (step == 1 or buf[hi + 1:hi + 2] == b"\0") and hi - i < 3000: hi += step
    t = buf[lo:hi]
    return t.decode("utf-16-le" if step == 2 else "utf-8", "replace")

# ------------------------------------------------------------------------------------- drives: never write to them

def mount_source(path):
    """(device, mount point) holding a path, from the system's mount table."""
    path = os.path.realpath(path); best = ("", "")
    if OS == "Linux":
        try:
            for line in open("/proc/self/mounts"):
                dev, mp = line.split()[:2]; mp = mp.replace("\\040", " ")
                if (path == mp or path.startswith(mp.rstrip("/") + "/")) and len(mp) >= len(best[1]): best = (dev, mp)
        except OSError:
            pass
    elif OS == "Darwin":
        rc, out = run(["df", "-P", path], 20)
        lines = out.strip().splitlines()
        if rc == 0 and len(lines) > 1:
            parts = lines[-1].split(); best = (parts[0], parts[-1])
    return best

@functools.lru_cache(None)
def win_letters():
    """{drive letter: disk number}, asked once: each PowerShell start takes seconds."""
    rc, txt = run(["powershell", "-NoProfile", "-Command", "Get-Partition | ForEach-Object { '{0} {1}' -f $_.DriveLetter, $_.DiskNumber }"], 60)
    return {m.group(1): m.group(2) for m in re.finditer(r"^([A-Z]) (\d+)\s*$", txt, re.M)} if rc == 0 else {}

@functools.lru_cache(None)
def mac_info(dev):
    rc, txt = run(["diskutil", "info", "-plist", dev], 30)
    try: return plistlib.loads(txt.encode())
    except Exception: return {}

def whole_disks(dev):
    """Physical disks behind a device name (Linux: through partitions, LVM, RAID; Mac: through APFS)."""
    out = set()
    if OS == "Linux":
        dev = os.path.realpath(dev); name = os.path.basename(dev)
        def up(n, depth=0):
            base = f"/sys/class/block/{n}"
            if depth > 6 or not os.path.exists(base): out.add(n); return
            try:
                back = open(base + "/loop/backing_file").read().strip()   # a disk image: the drive holding the image
                if back: out.update(drives_of(os.path.dirname(back) or "/")); out.add(n); return
            except OSError:
                pass
            slaves = glob.glob(base + "/slaves/*")
            if slaves:
                for s in slaves: up(os.path.basename(s), depth + 1)
                return
            if os.path.exists(base + "/partition"): out.add(os.path.basename(os.path.dirname(os.path.realpath(base))))
            else: out.add(n)
        up(name)
    elif OS == "Darwin":
        m = re.search(r"disk\d+", dev)
        if m:
            out.add(m.group())
            for s in mac_info(m.group()).get("APFSPhysicalStores", []):
                mm = re.search(r"disk\d+", s.get("APFSPhysicalStore", ""))
                if mm: out.add(mm.group())
    elif OS == "Windows":
        m = re.search(r"PhysicalDrive(\d+)", dev, re.I)
        if m: out.add("disk" + m.group(1))
        m = re.match(r"(?:\\\\[.?]\\)?([A-Za-z]):", dev)
        if m:
            out.add(m.group(1).upper() + ":")
            if m.group(1).upper() in win_letters(): out.add("disk" + win_letters()[m.group(1).upper()])
    return out

def drive_known(path, got):
    """Do we really know which physical disk this is on? If not, searching free space while saving there isn't safe."""
    if OS == "Linux":
        if any(os.path.exists("/sys/class/block/" + x) for x in got): return True
        mp = mount_source(path)[1]; fs = ""
        try:
            with open("/proc/self/mounts") as f:
                for line in f:
                    p = line.split()
                    if p[1].replace("\\040", " ") == mp: fs = p[2]
        except (OSError, IndexError): pass
        return fs in ("tmpfs", "ramfs", "nfs", "nfs4", "cifs", "smb3", "9p", "virtiofs")       # memory or another computer
    if OS == "Windows": return path.startswith("\\\\") or any(x.startswith("disk") for x in got)
    return any(re.match(r"disk\d", x) for x in got) or mount_source(path)[0].startswith("//")

def drives_of(path):
    if OS == "Windows":
        return whole_disks(os.path.splitdrive(os.path.abspath(path))[0] or "C:")
    dev, mp = mount_source(path)
    got = whole_disks(dev) if dev.startswith("/dev/") else set()
    if not got:
        try: got = {"st_dev:%d" % os.stat(path).st_dev}
        except OSError: pass
    return got

SAVE = "Unbrick Recovered"      # a folder with this name on a drive says: copies may be saved here

def folder_in(root, name):
    try: return next((os.path.join(root, n) for n in os.listdir(root) if n.lower() == name.lower() and os.path.isdir(os.path.join(root, n))), None)
    except OSError: return None

def places(theirs):
    """Plugged-in drives that can safely hold the copies: surely not the drive(s) being searched, writable, with room.
    [{path, name, free, chosen}], chosen first. chosen = the folder to save in, if the person already picked this drive."""
    if OS == "Darwin": roots = [p for p in glob.glob("/Volumes/*") if os.path.ismount(p) and mac_info(p).get("BusProtocol") != "Disk Image"]
    elif OS == "Windows":
        import ctypes
        roots = [f"{L}:\\" for L in sorted(win_letters()) if ctypes.windll.kernel32.GetDriveTypeW(f"{L}:\\") in (2, 3)]
    else:
        try:
            with open("/proc/self/mounts") as f: roots = [l.split()[1].replace("\\040", " ") for l in f if re.match(r"\S+ (/run)?/(media|mnt)/", l)]
        except OSError: roots = []
    out = []
    for r in dict.fromkeys(roots):
        try:
            d = drives_of(r); free = shutil.disk_usage(r).free
            if d & theirs or not drive_known(r, d) or free < 50 << 20 or not os.access(r, os.W_OK): continue
            if any(os.path.exists(os.path.join(r, x)) for x in ("Backups.backupdb", "backup_manifest.plist")): continue      # a Time Machine disk
        except OSError: continue
        stick = next((c for c in (os.path.join(r, "System files"), r) if os.path.isfile(os.path.join(c, "ScanAndFix", "gui.html"))), None)
        out.append({"path": r, "name": f"drive {r[:2]}" if OS == "Windows" else os.path.basename(r.rstrip("/")), "free": free,
                    "chosen": os.path.join(stick, "Recovered") if stick else folder_in(r, SAVE)})
    return sorted(out, key=lambda x: (not x["chosen"], -x["free"]))

def person():
    """(uid, gid) of the person Unbrick works for when it runs as root, or None."""
    if OS == "Windows" or os.geteuid() != 0: return None
    try:
        st = os.stat(os.environ.get("UNBRICK_HOME") or os.environ.get("UNBRICK_USER_HOME") or "/root")
        return (st.st_uid, st.st_gid) if st.st_uid else None
    except OSError: return None

def give_back(top):
    """What we saved belongs to the person, not to root (USB sticks without owners simply ignore this)."""
    who = person()
    if not who: return
    for d, _, fs in os.walk(top):
        for x in [d] + [os.path.join(d, f) for f in fs]:
            try: os.lchown(x, *who)
            except OSError: return

# ------------------------------------------------------------------------------------------------ the session

SECT = {"versions": "1 Earlier versions", "apps": "2 App and cloud copies", "previews": "2 App and cloud copies/Picture previews",
        "unnamed": "Pictures (names unknown)", "memory": "3 Pieces from memory (swap)", "free": "4 Free space (PhotoRec)",
        "repaired": "5 Repaired", "reconstructed": "6 Reconstructed (not original)"}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".cache", ".local", ".Trash", "$Recycle.Bin",
             "System Volume Information", ".npm", ".cargo", ".rustup", "venv", ".venv", "site-packages", ".gradle",
             "Recovered", SAVE, ".dropbox.cache", ".Spotlight-V100", ".fseventsd"}
SKIP_TOP = {"Library", "AppData", "snap", "proc", "sys", "dev"}      # only at the top of a home folder or drive: elsewhere it's the person's own folder

class Session:
    def __init__(self, stick, want, args, folder=None):
        self.stick, self.want, self.args = stick, want, args
        self.out = new_out_dir(folder or os.path.join(stick, "Recovered"))
        self.work = os.path.join(self.out, "_work"); self.mnt = os.path.join(self.out, "_mnt")
        self.found = []; self.places = []; self.redownload = []; self.unnamed = 0; self.snippets = 0
        self.hashes = set(); self.mounts = []; self.full = False; self.btrfs_top = {}
        self.deadline = time.time() + 60 * args.max_minutes
        self.walk_cap = 300_000; self.top = args.max_files; self.walked = 0; self.beat = time.time() + 60
        self.look = False       # the stick is on the drive being searched: say where things are, copy nothing onto it
        self.seen = {}          # copies already taken, so the same version in 24 snapshots is read once
        self.missed = []        # what couldn't be copied, and what couldn't be searched: said at the end, never swallowed
        self.unsearched = []

    def time_left(self): return self.deadline - time.time()

    @contextlib.contextmanager
    def share(self, part):
        """No step may use up the time the others need."""
        full = self.deadline; self.deadline = min(full, time.time() + part * self.time_left())
        try: yield
        finally: self.deadline = full

    def tick(self, how_far):
        """A sign of life every minute."""
        if time.time() > self.beat: self.beat = time.time() + 60; say(f"  Still looking, {how_far}...")

    def place(self, section, text):
        say(f"  {text}"); self.places.append((section, text))

    def note(self, section, n, text):
        """Counts go in the report; on screen only when something was found."""
        (self.place if n else lambda a, b: self.places.append((a, b)))(section, f"{text}: {many(n, 'match')}")

    def skipped(self, text):
        if text not in self.unsearched: self.unsearched.append(text)

    def _room(self, size):
        try:
            u = shutil.disk_usage(self.out)
            return u.free > size + min(200 * 1024 * 1024, u.total // 20)     # keep a little room free on the stick
        except OSError:
            return False

    def keep(self, src=None, data=None, section="apps", name="file", source="", orig="", score=0.0, why="",
             mtime=None, sub=None, here=False):
        """Copy a candidate (file or bytes) onto the stick. Same contents twice are kept once.
        here: an ordinary file that is still on the computer, so it is only pointed at, not copied."""
        if self.full: return None
        try: size = len(data) if data is not None else (os.path.getsize(src) if src else 0)
        except OSError: return None                          # it vanished meanwhile (caches do that)
        if src and mtime:                                    # same name, size and date: the same version (of a snapshot, or a second path to it)
            sig = (os.path.basename(orig or src), size, int(mtime)) if section == "versions" else (src,)
            if sig in self.seen: return None
            self.seen[sig] = 1
        def add(path, more="", **k):
            self.found.append({"score": round(score, 3), "file": path, "source": source, "original": orig or src or "", "why": why + more,
                               "section": section, "size": size, "date": fmt_time(mtime) if mtime else "", **k}); return path
        if here: return add(src, here=True) if self.want.words or self.want.when else None      # "photos": the ones still here aren't lost
        if self.look:
            if section == "unnamed": return None
            inside = not src or src.startswith((self.mnt, "\\\\"))      # in a snapshot, or put together from pieces
            return add((orig or name) if inside else src, "; can only be saved to another drive" if inside else "", inside=inside)
        if not self._room(size):
            self.missed.append(f"{name} ({human(size)}): not enough room")
            if not self._room(20 << 20): self.full = True; say("  The drive for the copies is full, so no more copies are saved.")
            return None
        folder = os.path.join(self.out, SECT[section], *( [sub] if sub else []))
        if section == "versions" and (m := re.search(r"\d{4}-\d{2}-\d{2}", source)):      # the date shows in the name
            stem, ext = os.path.splitext(name); name = f"{stem} ({'deleted' if 'deleted' in source else 'version'} {m.group()}){ext}"
        dest = unique_path(folder, name); h = hashlib.sha1()
        try:
            with open(dest, "wb") as o:
                if data is not None: h.update(data); o.write(data)
                else:
                    with open(src, "rb") as i:
                        for chunk in iter(lambda: i.read(1 << 20), b""): h.update(chunk); o.write(chunk)
        except OSError as e:
            try: os.remove(dest)
            except OSError: pass
            why_not = "too big for the way this drive is formatted" if e.errno == 27 or size >= 4 << 30 else "couldn't be read or saved"
            if section != "unnamed": self.missed.append(f"{name} ({human(size)}): {why_not}")
            return None
        dig = h.hexdigest()
        if dig in self.hashes:
            os.remove(dest); return None
        self.hashes.add(dig)
        if mtime:
            try: os.utime(dest, (mtime, mtime))
            except (OSError, OverflowError, ValueError): pass
        return dest if section == "unnamed" else add(dest)

    # -------------------------------------------------------------------------------------- file walking
    def walk(self, root, depth=14, skip=SKIP_DIRS, cap=None):
        stack = [(root, 0)]; n = 0; cap = cap or self.walk_cap
        while stack:
            d, lv = stack.pop()
            try: it = os.scandir(d)
            except PermissionError:
                if lv <= 1 and skip is SKIP_DIRS and not d.startswith(self.mnt): self.skipped(f"the folder {d} (this computer didn't allow it)")
                continue
            except OSError: continue
            top = lv == 0 or os.path.basename(os.path.dirname(d)).lower() in ("users", "home")
            with it:
                for e in it:
                    n += 1; self.walked += 1
                    if self.time_left() < 0: return
                    if n > cap: self.skipped(f"part of {root}, which holds a very large number of files"); return
                    self.tick(f"{self.walked:,} files so far")
                    try:
                        if e.is_dir(follow_symlinks=False):
                            if skip is SKIP_DIRS and top and e.name in SKIP_TOP: continue
                            if OS == "Windows" and getattr(e.stat(follow_symlinks=False), "st_reparse_tag", 0) == 0xA0000003: continue      # a signpost to another folder
                            if lv < depth and e.name not in skip and os.path.join(d, e.name) != self.out: stack.append((e.path, lv + 1))
                        elif e.is_file(follow_symlinks=False):
                            yield e
                    except OSError:
                        continue

    def search(self, root, section, source, content=False, orig_of=None, name_of=None, top=None, depth=14, skip=SKIP_DIRS, here=False):
        """Rank files under root against what the person lost; copy the best. Returns number of matches."""
        hits = []
        for e in self.walk(root, depth, skip):
            nm = name_of(e.path) if name_of else e.name
            if not content and self.want.words and self.want.name_score(nm)[0] < 0.45: continue
            try: st = e.stat(follow_symlinks=False)
            except OSError: continue
            text = None
            if content and st.st_size < 30_000_000 and self.want.words: text = doc_text(e.path)
            kind = quick_kind(e.path, self.want, force=content)
            sc, why = self.want.score(nm, st.st_mtime, kind, text)
            if content and kind in ZIPDOCS | {"pdf", "doc", "rtf"} and not nm.lower().endswith("." + kind):
                nm = os.path.splitext(nm)[0] + "." + kind          # a .bak / .asd / .tmp that is really a document
            if sc >= THRESH: hits.append((sc, e.path, nm, st, why))
        hits.sort(key=lambda h: -h[0])
        for sc, p, nm, st, why in hits[:top or self.top]:
            self.keep(p, section=section, name=nm, source=source, orig=orig_of(p) if orig_of else p, score=sc, why=why, mtime=st.st_mtime, here=here)
        return len(hits)

# --------------------------------------------------------------------------------------- where people's files are

def homes():
    out = [h for h in (os.environ.get("UNBRICK_HOME"), os.environ.get("UNBRICK_USER_HOME")) if h]      # the person's own comes first
    if OS == "Windows":
        for L in "CDEFGHIJKLMNOPQRSTUVWXYZ":
            base = f"{L}:\\Users"
            if os.path.isdir(base):
                try: names = os.listdir(base)
                except OSError: continue
                for n in names:
                    p = os.path.join(base, n)
                    if n not in ("Public", "Default", "Default User", "All Users") and os.path.isdir(os.path.join(p, "AppData")): out.append(p)
    else:
        if is_admin():
            bases = ["/Users"] if OS == "Darwin" else ["/home"] + [x for d in DRIVES for sub in ("home", "Users") for x in glob.glob(d + "/" + sub)]
            for base in bases:
                if os.path.isdir(base):
                    try: out += [os.path.join(base, n) for n in os.listdir(base) if n not in ("Shared", "Guest", "Public", "Default", "Default User", "All Users", "desktop.ini") and not n.startswith(".")]
                    except OSError: pass
            if os.path.isdir("/root"): out.append("/root")
        out.append(os.path.expanduser("~"))
    seen = set(); res = []
    for h in out:
        r = os.path.realpath(h)
        if r not in seen and os.path.isdir(r): seen.add(r); res.append(r)
    return res

# ------------------------------------------------------------------------------------------- 1 earlier versions

FDA = "allow Unbrick in System Settings, Privacy & Security, Full Disk Access"
REFUSED = []                    # what the system wouldn't even let us list

def newest(snap):
    """Sort key: the date in the label, else the snapshot's number."""
    m = re.search(r"(\d{4})-(\d\d)-(\d\d)(?:\D(\d\d)\D?(\d\d))?", snap[0])
    return (1, "".join(x or "00" for x in m.groups())) if m else (0, (re.findall(r"\d+", snap[0]) or ["0"])[-1].rjust(12, "0"))

def list_snapshots():
    """[(label, kind, info)], newest first, without mounting anything."""
    return sorted(_snapshots(), key=newest, reverse=True)

def _snapshots():
    out = []
    if OS == "Darwin":
        rc, txt = run(["tmutil", "listlocalsnapshots", "/"], 60)
        for m in re.finditer(r"(com\.apple\.TimeMachine\.(\d{4}-\d{2}-\d{2})-(\d{2})(\d{2})(\d{2})(?:\.local)?)", txt):
            out.append((f"Time Machine snapshot {m.group(2)} {m.group(3)}:{m.group(4)}", "tm", m.group(1)))
        rc, txt = run(["tmutil", "listbackups"], 60)
        if "Full Disk Access" in txt: REFUSED.append(f"Time Machine backups ({FDA})")
        for line in txt.splitlines():
            if line.startswith("/") and os.path.isdir(line.strip()):
                out.append(("Time Machine backup " + os.path.basename(line.strip()).replace(".backup", ""), "tmbackup", line.strip()))
    elif OS == "Windows":
        ps = ("$v=@{}; Get-CimInstance Win32_Volume | % { $v[$_.DeviceID]=$_.DriveLetter }; "
              "Get-CimInstance Win32_ShadowCopy | % { '{0}|{1}|{2}' -f $_.DeviceObject, $v[$_.VolumeName], $_.InstallDate.ToString('yyyy-MM-dd HH:mm') }")
        rc, txt = run(["powershell", "-NoProfile", "-Command", ps], 120)
        for line in txt.splitlines():
            p = line.strip().split("|")
            if len(p) == 3 and "GLOBALROOT" in p[0]: out.append((f"Windows earlier version {p[2]} of {p[1] or '?'}", "vss", (p[0], p[1])))
        if not out:
            rc, txt = run(["vssadmin", "list", "shadows"], 120)
            for blk in re.split(r"\r?\n\s*\r?\n", txt):
                d = re.search(r"(\\\\\?\\GLOBALROOT\\Device\\HarddiskVolumeShadowCopy\d+)", blk); l = re.search(r"\(([A-Z]:)\)", blk)
                if d: out.append((f"Windows earlier version of {l.group(1) if l else '?'}", "vss", (d.group(1), l.group(1) if l else "")))
    elif OS == "Linux":
        for d in sorted(glob.glob("/.snapshots/*/snapshot") + glob.glob("/home/.snapshots/*/snapshot")):
            out.append((f"snapper snapshot {d.split('/')[-2]}", "dir", (d, "/home" if d.startswith("/home/") else "/")))
        for d in sorted(glob.glob("/timeshift/snapshots/*/localhost")):
            out.append((f"Timeshift snapshot {d.split('/')[-2]}", "dir", (d, "/")))
        if not out:
            seen = set()
            for line in open("/proc/self/mounts"):
                dev, mp, fs = line.split()[:3]
                if fs != "btrfs" or dev in seen: continue
                seen.add(dev)
                rc, txt = run(["btrfs", "subvolume", "list", "-s", mp], 60)
                for m in re.finditer(r"otime (\S+ \S+).*? path (.+)", txt):
                    out.append((f"btrfs snapshot {m.group(1)[:16]} ({m.group(2)})", "btrfs", (dev, m.group(2))))
        rc, txt = run(["lvs", "--noheadings", "--separator", "|", "-o", "lv_path,lv_attr,origin,lv_time"], 60)
        for line in txt.splitlines():
            p = [x.strip() for x in line.split("|")]
            if len(p) >= 4 and p[1][:1] in ("s", "S") and p[2]:
                out.append((f"LVM snapshot {os.path.basename(p[0])} of {p[2]} ({p[3][:16]})", "lvm", (p[0], os.path.join(os.path.dirname(p[0]), p[2]))))
    return out

def mount_ro(s, dev, opts):
    mp = os.path.join(s.mnt, str(len(s.mounts) + 1)); os.makedirs(mp, exist_ok=True)
    rc, _ = run(["mount", "-o", opts, dev, mp], 120)
    if rc != 0: return None
    s.mounts.append(mp); return mp

def mount_point_of(dev):
    real = os.path.realpath(dev)
    try:
        for line in open("/proc/self/mounts"):
            d, mp = line.split()[:2]
            if os.path.realpath(d) == real: return mp.replace("\\040", " ")
    except OSError:
        pass
    return None

def earlier_versions(s, folders):
    snaps = list_snapshots(); refused = 0
    for r in REFUSED: s.skipped(r)
    if not snaps:
        if not is_admin() and OS != "Darwin": s.skipped("earlier versions of your files (needs administrator rights)")
        s.note("versions", 0, "Earlier versions kept by this computer"); return
    s.place("versions", f"This computer keeps {many(len(snaps), 'earlier version')} of its files. Looking through them, newest first.")
    roots = []   # (label, root of snapshot, base path it mirrors)
    vol = "/System/Volumes/Data" if os.path.isdir("/System/Volumes/Data") else "/"
    opened = {}  # Time Machine snapshot -> where it is open
    if not is_admin():
        tm = [x for x in snaps if x[1] == "tm"][:40]
        if OS != "Darwin": s.skipped("earlier versions of your files (needs administrator rights)"); return
        if tm and sys.stdin and sys.stdin.isatty():      # one password box for all of them; they are only opened read-only
            say("  Opening them needs your Mac password: macOS asks for it once, in its own window.")
            q = lambda x: "'" + x.replace("'", "'\\''") + "'"; cmds = []
            for _, _, info in tm:
                mp = os.path.join(s.mnt, str(len(opened) + 1)); os.makedirs(mp, exist_ok=True); opened[info] = mp
                cmds.append(f"/sbin/mount_apfs -o ro,nobrowse -s {q(info)} {q(vol)} {q(mp)}")
            run(["osascript", "-e", f"do shell script {json.dumps('; '.join(cmds) + '; true', ensure_ascii=False)} with administrator privileges"], 300)
            opened = {k: mp for k, mp in opened.items() if os.path.ismount(mp)}; s.mounts += opened.values()
            refused += len(tm) - len(opened)                 # also when the password box was closed
        elif tm: s.skipped("earlier versions of your files (needs administrator rights)")
    for label, kind, info in snaps:
        if s.time_left() < 0: break
        if kind == "tm":
            mp = opened.get(info)
            if not mp and is_admin():
                mp = os.path.join(s.mnt, str(len(s.mounts) + 1)); os.makedirs(mp, exist_ok=True)
                rc, _ = run(["mount_apfs", "-o", "ro,nobrowse", "-s", info, vol, mp], 120)
                if rc == 0: s.mounts.append(mp)
                else: mp = None; refused += 1
            if mp: roots.append((label, mp, "/"))
        elif kind == "tmbackup":
            try: roots += [(label, os.path.join(info, vol), "/") for vol in os.listdir(info)]
            except OSError: refused += 1
        elif kind == "vss":
            dev, letter = info
            if letter: roots.append((label, dev + "\\", letter + "\\"))
        elif kind == "dir":
            roots.append((label, info[0], info[1]))
        elif kind == "btrfs":
            dev, rel = info
            if dev not in s.btrfs_top: s.btrfs_top[dev] = mount_ro(s, dev, "ro,subvolid=5")
            top = s.btrfs_top[dev]
            if top:
                for f in folders:
                    for m in [l.split()[1] for l in open("/proc/self/mounts") if l.split()[0] == dev]:
                        if f.startswith(m.rstrip("/") + "/") or f == m: roots.append((label, os.path.join(top, rel), m))
        elif kind == "lvm":
            snap, origin = info; base = mount_point_of(origin)
            if not base: continue
            rc, fs = run(["blkid", "-o", "value", "-s", "TYPE", snap], 30); fs = fs.strip()
            opts = "ro,noload" if fs.startswith("ext") else "ro,nouuid,norecovery" if fs == "xfs" else "ro"
            mp = mount_ro(s, snap, opts)
            if mp: roots.append((label, mp, base))
            else: refused += 1
    if refused: s.skipped(many(refused, "earlier version") + " that wouldn't open" + (f" ({FDA})" if OS == "Darwin" and not REFUSED else ""))
    seen = set(); left = len(roots)
    for label, root, base in roots:
        if s.time_left() < 0: s.skipped(f"the {left} oldest of {len(roots)} earlier versions (time ran out)"); break
        left -= 1; before = len(s.found)
        for f in folders:
            if OS == "Windows":
                if not f.upper().startswith(base.upper()): continue
                inside = os.path.join(root, f[len(base):])
            else:
                if not (f == base or f.startswith(base.rstrip("/") + "/")): continue
                inside = os.path.join(root, os.path.relpath(f, base))
            if (inside in seen) or not os.path.isdir(inside): continue
            seen.add(inside)
            def orig(p, root=root, base=base): return os.path.join(base, os.path.relpath(p, root))
            def name_of(p): return os.path.basename(p)
            s.search(inside, "versions", label, orig_of=orig, name_of=name_of, top=s.top // 2)
        if len(s.found) > before: s.note("versions", len(s.found) - before, label)

def file_history(s):
    """Windows File History on any connected drive: names like 'budget (2026_12_01 10_00_00 UTC).xlsx'."""
    if OS != "Windows": return
    for L in "DEFGHIJKLMNOPQRSTUVWXYZ":
        fh = f"{L}:\\FileHistory"
        if os.path.isdir(fh):
            n = s.search(fh, "versions", "Windows File History", name_of=lambda p: re.sub(r" \(\d{4}_\d\d_\d\d \d\d_\d\d_\d\d UTC\)", "", os.path.basename(p)))
            s.note("versions", n, f"File History on drive {L}:")

def trash(s, hs):
    found = 0
    for h in hs:
        info = os.path.join(h, ".local/share/Trash/info")
        if os.path.isdir(info):                        # Linux trash remembers where each file was
            for t in glob.glob(os.path.join(info, "*.trashinfo")):
                try:
                    with open(t, encoding="utf-8", errors="replace") as f: txt = f.read()
                except OSError: continue
                pm = re.search(r"^Path=(.*)$", txt, re.M); dm = re.search(r"^DeletionDate=(.*)$", txt, re.M)
                orig = urllib.parse.unquote(pm.group(1)) if pm else ""
                f = os.path.join(h, ".local/share/Trash/files", os.path.basename(t)[:-10])
                if os.path.isdir(f):
                    found += s.search(f, "versions", "Trash", orig_of=lambda p, f=f, o=orig: os.path.join(o, os.path.relpath(p, f)))
                elif os.path.isfile(f):
                    st = os.stat(f); sc, why = s.want.score(os.path.basename(orig or f), st.st_mtime, kind_of(f) if s.want.types else None)
                    if sc >= THRESH:
                        found += 1
                        s.keep(f, section="versions", name=os.path.basename(orig or f), source="Trash" + (f" (deleted {dm.group(1)[:10]})" if dm else ""),
                               orig=orig, score=sc, why=why, mtime=st.st_mtime)
        for t in (os.path.join(h, ".Trash"), os.path.join(h, "Library/Mobile Documents/com~apple~CloudDocs/.Trash")):
            if not os.path.isdir(t): continue
            try: os.listdir(t)
            except OSError: s.skipped(f"the Trash of {os.path.basename(h)} (this Mac didn't allow it: open the Trash and look there yourself)"); continue
            found += s.search(t, "versions", "Trash", skip=set())
    for t in glob.glob("/Volumes/*/.Trashes/*") + [x for r in DRIVES for x in glob.glob(r + "/.Trash-*/files")]:
        found += s.search(t, "versions", "Trash on " + os.path.basename(t.split("/.Trash")[0]), skip=set())
    if OS != "Darwin":                                 # Linux: a Windows drive that is plugged in or opened from the stick
        tops = [f"{L}:\\" for L in "CDEFGHIJKLMNOPQRSTUVWXYZ"] if OS == "Windows" else [x for r in DRIVES for x in glob.glob(r)]
        for top in tops:
            for i in dict.fromkeys(x for b in (("$Recycle.Bin",) if OS == "Windows" else ("$Recycle.Bin", "$RECYCLE.BIN")) for x in glob.glob(os.path.join(top, b, "*", "$I*"))):
                try:
                    with open(i, "rb") as f: d = f.read(4096)
                    ver = struct.unpack("<Q", d[:8])[0]; ft = struct.unpack("<Q", d[16:24])[0]
                    orig = (d[24:544] if ver == 1 else d[28:28 + 2 * struct.unpack("<I", d[24:28])[0]]).decode("utf-16-le", "replace").split("\0")[0]
                    when = (datetime.datetime(1601, 1, 1) + datetime.timedelta(microseconds=ft // 10)).strftime("%Y-%m-%d")
                except (OSError, struct.error, OverflowError):
                    continue
                r = os.path.join(os.path.dirname(i), "$R" + os.path.basename(i)[2:]); orig = orig if OS == "Windows" else orig.replace("\\", "/")
                if os.path.isdir(r):
                    found += s.search(r, "versions", f"Recycle Bin (deleted {when})", orig_of=lambda p, r=r, o=orig: os.path.join(o, os.path.relpath(p, r)))
                elif os.path.isfile(r):
                    st = os.stat(r); sc, why = s.want.score(os.path.basename(orig), st.st_mtime, kind_of(r) if s.want.types else None)
                    if sc >= THRESH:
                        found += 1
                        s.keep(r, section="versions", name=os.path.basename(orig), source=f"Recycle Bin (deleted {when})", orig=orig, score=sc, why=why, mtime=st.st_mtime)
    s.note("versions", found, "Recycle Bin" if OS == "Windows" else "Trash")

# --------------------------------------------------------------------------------------------- 2 app copies

def app_places(h):
    """(label, folder, read contents?) for app autosave, backup, mail and cloud folders in one home folder."""
    J = os.path.join; G = lambda p: glob.glob(J(h, p))
    if OS == "Darwin":
        office = [J(c, "Data/Library/Preferences/AutoRecovery") for c in G("Library/Containers/com.microsoft.*")]
        return ([("Office AutoRecovery", p, True) for p in office] +
                [("Mac app autosave", p, True) for p in G("Library/Autosave Information") + G("Library/Containers/*/Data/Library/Autosave Information")] +
                [("LibreOffice backup", J(h, "Library/Application Support/LibreOffice/4/user/backup"), True),
                 ("Apple Mail attachments", J(h, "Library/Containers/com.apple.mail/Data/Library/Mail Downloads"), False)] +
                [("Apple Mail attachments", p, False) for p in G("Library/Mail/V*")] +
                [("Outlook attachments", p, False) for p in G("Library/Group Containers/*.Office/Outlook/Outlook 15 Profiles/*/Data/Message Attachments")] +
                [("cloud folder " + os.path.basename(p), p, False) for p in G("Library/CloudStorage/*")] +
                [("iCloud Drive", J(h, "Library/Mobile Documents"), False), ("Dropbox cache", J(h, "Dropbox/.dropbox.cache"), False)])
    if OS == "Windows":
        L, R = J(h, "AppData", "Local"), J(h, "AppData", "Roaming")
        return ([("Office unsaved files", J(L, "Microsoft", "Office", "UnsavedFiles"), True)] +
                [("Office AutoRecovery", J(R, "Microsoft", a), True) for a in ("Word", "Excel", "PowerPoint")] +
                [("LibreOffice backup", J(R, "LibreOffice", "4", "user", "backup"), True),
                 ("Notepad++ backup", J(R, "Notepad++", "backup"), True),
                 ("Outlook attachments", J(L, "Microsoft", "Windows", "INetCache", "Content.Outlook"), False)] +
                [("Notepad unsaved tabs", p, True) for p in glob.glob(J(L, "Packages", "Microsoft.WindowsNotepad_*", "LocalState", "TabState"))] +
                [("Mail app attachments", p, False) for p in glob.glob(J(L, "Packages", "microsoft.windowscommunicationsapps_*", "LocalState", "Files"))] +
                [("cloud folder " + os.path.basename(p), p, False) for p in G("OneDrive*") + G("Dropbox") + G("Google Drive") + G("iCloudDrive")] +
                [("Dropbox cache", J(h, "Dropbox", ".dropbox.cache"), False)])
    return ([("LibreOffice backup", J(h, ".config/libreoffice/4/user/backup"), True),
             ("Evolution mail attachments", J(h, ".cache/evolution/mail"), False),
             ("Dropbox cache", J(h, "Dropbox/.dropbox.cache"), False)] +
            [("editor swap folder", p, False) for p in (J(h, ".vim/swap"), J(h, ".local/state/nvim/swap"), J(h, ".local/share/nvim/swap"), J(h, ".cache/vim/swap"))] +
            [("emacs autosave", J(h, ".emacs.d/auto-save-list"), True)] +
            [("cloud folder " + os.path.basename(p), p, False) for p in G("Dropbox") + G("OneDrive*") + G("Google Drive") + G("GoogleDrive")])

SWAPNAME = re.compile(r"^\.?(.+)\.sw[a-p]$")

def vim_swap(path):
    """Text and original name from a Vim swap file (left behind when Vim or the computer crashed)."""
    try:
        with open(path, "rb") as f: data = f.read(64_000_000)
    except OSError:
        return None, None
    if not data.startswith(b"b0VIM "): return None, None
    fname = data[108:108 + 900].split(b"\0")[0].decode("utf-8", "replace")
    page = int.from_bytes(data[12:16], "little")
    if page not in (1024, 2048, 4096, 8192, 16384, 32768, 65536): page = 4096
    blocks = {k: data[k * page:(k + 1) * page] for k in range(len(data) // page)}

    def data_lines(blk):
        if blk[:2] not in (b"ad", b"da"): return None
        start, end = struct.unpack("<II", blk[8:16])
        for idx_at, cnt_fmt in ((24, "<Q"), (20, "<I")):
            cnt = struct.unpack(cnt_fmt, blk[16:16 + struct.calcsize(cnt_fmt)])[0]
            if 0 < cnt < page // 4 and idx_at + 4 * cnt <= start:
                lines = []
                for i in range(cnt):
                    o = struct.unpack("<I", blk[idx_at + 4 * i:idx_at + 4 * i + 4])[0] & 0x7FFFFFFF
                    if not start <= o < len(blk): break
                    lines.append(blk[o:blk.find(b"\0", o)].decode("utf-8", "replace"))
                else:
                    return lines
        return None

    order = []
    def tree(k, depth=0):
        blk = blocks.get(k, b"")
        if blk[:2] in (b"tp", b"pt") and depth < 20:
            cnt = struct.unpack("<H", blk[2:4])[0]
            for i in range(min(cnt, page // 32)):
                bn = struct.unpack("<Q", blk[8 + 32 * i:16 + 32 * i])[0]
                if bn in blocks and bn != k: tree(bn, depth + 1)
        elif blk[:2] in (b"ad", b"da"):
            order.append(k)
    tree(1)
    if not order: order = [k for k, b in blocks.items() if b[:2] in (b"ad", b"da")]
    lines = []
    for k in order:
        ls = data_lines(blocks[k])
        if ls is not None: lines += ls
    text = "\n".join(lines)
    if not text.strip(): text = printable_text(data[page:])
    return fname, text

def name_patterns(s, roots):
    """One walk over the person's folders: similar names (copies, '(1)', .bak), editor swap and autosave files,
    Word temp copies (~WRL....tmp)."""
    found = 0; hits = []       # the best ones are copied at the end: "photo" matches every photo on the drive
    def keep(p=None, **k): hits.append((p, k))
    for root in roots:
        for e in s.walk(root):
            n = e.name
            try: st = e.stat(follow_symlinks=False)
            except OSError: continue
            m = SWAPNAME.match(n)
            if m and st.st_size >= 1024:
                orig, text = vim_swap(e.path)
                if orig is not None and text:
                    sc, why = s.want.score(os.path.basename(orig), st.st_mtime, None, text)
                    if sc >= THRESH:
                        found += 1
                        keep(data=text.encode("utf-8"), section="apps", name=os.path.basename(orig) or m.group(1),
                               source="Vim swap file (left by an editor crash)", orig=orig,
                               score=sc, why=why + "; rebuilt from the editor's swap file", mtime=st.st_mtime)
                continue
            em = re.match(r"^#(.+)#$", n) or re.match(r"^(.+)~$", n) or re.match(r"^(.+)\.(?:bak|old|backup|orig)$", n, re.I)
            if em:
                sc, why = s.want.score(em.group(1), st.st_mtime, None)
                if sc >= THRESH:
                    found += 1
                    keep(e.path, section="apps", name=em.group(1), source="editor / app backup copy", orig=e.path, score=sc, why=why, mtime=st.st_mtime)
                continue
            if re.match(r"^~WR[LDF]\d+\.tmp$|^~\$|\.asd$|\.wbk$|\.xar$", n, re.I):
                if st.st_size < 2048: continue                       # Office "owner" lock files hold no content
                text = doc_text(e.path) if s.want.words else None; kind = kind_of(e.path)
                sc, why = s.want.score(n, st.st_mtime, kind, text)
                if sc >= THRESH:
                    found += 1; ext = "." + kind if kind in ZIPDOCS | {"doc", "pdf", "rtf"} else os.path.splitext(n)[1]
                    keep(e.path, section="apps", name=os.path.splitext(n)[0] + ext, source="Office temporary copy", orig=e.path,
                           score=sc, why=why, mtime=st.st_mtime)
                continue
            sc, why = s.want.score(n, st.st_mtime, quick_kind(e.path, s.want))
            if sc >= THRESH:
                found += 1
                keep(e.path, section="apps", name=n, source="your folders", orig=e.path, score=sc, why=why, mtime=st.st_mtime, here=True)
                if len(hits) > 20 * s.top: hits.sort(key=lambda h: -h[1]["score"]); del hits[s.top:]
    hits.sort(key=lambda h: -h[1]["score"])
    for p, k in hits[:s.top]: s.keep(p, **k)
    return found

def png_text(path):
    try:
        with open(path, "rb") as f: data = f.read(65536)
    except OSError:
        return {}
    out = {}
    for t, d in png_chunks(data):
        if t == b"tEXt" and b"\0" in d:
            k, v = d.split(b"\0", 1); out[k.decode("latin-1")] = v.decode("latin-1")
        if t == b"IDAT": break
    return out

def thumbnails(s, hs):
    found = 0; unnamed = 0
    for h in hs:                                       # Linux / freedesktop: each thumbnail remembers its file
        for p in glob.glob(os.path.join(h, ".cache/thumbnails/*/*.png")) + glob.glob(os.path.join(h, ".thumbnails/*/*.png")):
            meta = png_text(p); uri = meta.get("Thumb::URI", "")
            if not uri: continue
            orig = urllib.parse.unquote(urllib.parse.urlparse(uri).path); nm = os.path.basename(orig)
            mt = meta.get("Thumb::MTime"); mt = float(mt) if mt and mt.isdigit() else os.path.getmtime(p)
            sc, why = s.want.score(nm, mt, os.path.splitext(nm)[1].lower().lstrip("."))
            if sc >= THRESH:
                found += 1
                s.keep(p, section="previews", name=os.path.splitext(nm)[0] + " (preview from thumbnail).png", source="thumbnail cache (small preview only)",
                       orig=orig, score=sc * 0.95, why=why + "; only a small preview survives", mtime=mt)
        if OS == "Windows" and s.want.wants_pictures():   # Windows thumbcache: pictures without names
            for db in glob.glob(os.path.join(h, "AppData", "Local", "Microsoft", "Windows", "Explorer", "thumbcache_*.db")):
                unnamed += carve_unnamed(s, db, "Windows thumbnail cache", limit=400)
    if OS == "Darwin" and not s.look:                     # QuickLook cache knows file names
        dirs = glob.glob("/private/var/folders/*/*/C/com.apple.QuickLook.thumbnailcache")
        for d in dirs:
            db = os.path.join(d, "index.sqlite"); blob = os.path.join(d, "thumbnails.data")
            if not os.path.isfile(db) or not os.path.isfile(blob): continue
            try:
                con = sqlite3.connect("file:" + urllib.parse.quote(db) + "?mode=ro&immutable=1", uri=True)
                rows = con.execute("select f.folder, f.file_name, t.width, t.height, t.bytesperrow, t.bitmapdata_location, "
                                   "t.bitmapdata_length from files f join thumbnails t on t.file_id = f.rowid").fetchall()
                con.close()
                with open(blob, "rb") as bf:
                    for folder, name, w, h2, bpr, loc, ln in rows:
                        sc, why = s.want.score(name or "", None, os.path.splitext(name or "")[1].lower().lstrip("."))
                        if sc < THRESH or not w or not h2: continue
                        bf.seek(loc); raw = bf.read(ln); rgb = bytearray(w * h2 * 3)
                        for y in range(h2):
                            r = raw[y * bpr:y * bpr + w * 4]; rgb[y * w * 3:(y + 1) * w * 3:3] = r[0::4]
                            rgb[y * w * 3 + 1:(y + 1) * w * 3:3] = r[1::4]; rgb[y * w * 3 + 2:(y + 1) * w * 3:3] = r[2::4]
                        os.makedirs(os.path.join(s.out, SECT["previews"]), exist_ok=True)
                        dest = unique_path(os.path.join(s.out, SECT["previews"]), os.path.splitext(name)[0] + " (preview from thumbnail).png")
                        png_write(dest, w, h2, rgb); found += 1
                        s.found.append({"score": round(sc * 0.95, 3), "file": dest, "source": "Mac QuickLook thumbnail cache (small preview only)",
                                        "original": os.path.join(urllib.parse.unquote(folder or ""), name), "why": why, "section": "previews",
                                        "size": os.path.getsize(dest), "date": ""})
            except (sqlite3.Error, OSError, ValueError, struct.error):
                continue
    s.note("apps", found, "Small previews of pictures")
    if unnamed: s.place("apps", f"Small previews without a name: {unnamed}")

def carve_unnamed(s, path, label, limit=300):
    """Pictures inside a cache file that has no names (Windows thumbcache)."""
    n = 0
    try:
        with open(path, "rb") as f:
            data = f.read(500_000_000); bio = io.BytesIO(data)
            for sig, kind in SIGS[:2]:
                i = data.find(sig)
                while i >= 0 and n < limit and s.unnamed < 600:
                    b = carve_one(bio, i, kind, len(data))
                    if b and s.keep(data=b, section="unnamed", name=f"{label} {i}.{kind}", sub=None):
                        n += 1; s.unnamed += 1
                    i = data.find(sig, i + 1)
    except OSError:
        pass
    return n

def browser_profiles(h):
    J = os.path.join
    if OS == "Darwin":
        chrome = [J(h, "Library/Application Support", b) for b in ("Google/Chrome", "Microsoft Edge", "BraveSoftware/Brave-Browser", "Chromium")]
        ff = glob.glob(J(h, "Library/Application Support/Firefox/Profiles/*"))
        caches = [J(h, "Library/Caches", b) for b in ("Google/Chrome", "Microsoft Edge", "BraveSoftware/Brave-Browser")] + glob.glob(J(h, "Library/Caches/Firefox/Profiles/*/cache2"))
    elif OS == "Windows":
        L = J(h, "AppData", "Local")
        chrome = [J(L, b, "User Data") for b in ("Google\\Chrome", "Microsoft\\Edge", "BraveSoftware\\Brave-Browser", "Chromium")]
        ff = glob.glob(J(h, "AppData", "Roaming", "Mozilla", "Firefox", "Profiles", "*"))
        caches = chrome + glob.glob(J(L, "Mozilla", "Firefox", "Profiles", "*", "cache2"))
    else:
        chrome = [J(h, ".config", b) for b in ("google-chrome", "chromium", "microsoft-edge", "BraveSoftware/Brave-Browser")]
        ff = glob.glob(J(h, ".mozilla/firefox/*")) + glob.glob(J(h, "snap/firefox/common/.mozilla/firefox/*"))
        caches = [J(h, ".cache", b) for b in ("google-chrome", "chromium", "microsoft-edge")] + glob.glob(J(h, ".cache/mozilla/firefox/*/cache2"))
    return chrome, ff, caches

def ro_sqlite(path, s):
    """Open a browser database without changing it (copy it to the stick first if the browser holds it locked)."""
    try:
        con = sqlite3.connect("file:" + urllib.parse.quote(path.replace("\\", "/")) + "?mode=ro&immutable=1", uri=True)
        con.execute("select 1").fetchone(); return con
    except sqlite3.Error:
        pass
    if s.look: return None
    try:
        os.makedirs(s.work, exist_ok=True); tmp = unique_path(s.work, "db"); shutil.copyfile(path, tmp)
        return sqlite3.connect(tmp)
    except (OSError, sqlite3.Error):
        return None

def downloads(s, hs):
    """Download history: what can simply be downloaded again."""
    for h in hs:
        chrome, ff, _ = browser_profiles(h)
        for base in chrome:
            for db in glob.glob(os.path.join(base, "*", "History")):
                con = ro_sqlite(db, s)
                if not con: continue
                try:
                    q = ("select d.target_path, d.start_time, (select url from downloads_url_chains c where c.id = d.id "
                         "order by chain_index desc limit 1) from downloads d")
                    for path, st, url in con.execute(q):
                        t = st / 1e6 - 11644473600 if st else None
                        sc, why = s.want.score(os.path.basename(path or ""), t, None)
                        if sc >= THRESH and url: s.redownload.append((sc, os.path.basename(path), url, fmt_time(t) if t else "", why))
                except sqlite3.Error:
                    pass
                con.close()
        for prof in ff:
            db = os.path.join(prof, "places.sqlite")
            if not os.path.isfile(db): continue
            con = ro_sqlite(db, s)
            if not con: continue
            try:
                q = ("select a.content, p.url, a.dateAdded from moz_annos a join moz_places p on p.id = a.place_id "
                     "join moz_anno_attributes n on n.id = a.anno_attribute_id where n.name = 'downloads/destinationFileURI'")
                for uri, url, added in con.execute(q):
                    nm = os.path.basename(urllib.parse.unquote(urllib.parse.urlparse(uri).path)); t = added / 1e6 if added else None
                    sc, why = s.want.score(nm, t, None)
                    if sc >= THRESH: s.redownload.append((sc, nm, url, fmt_time(t) if t else "", why))
            except sqlite3.Error:
                pass
            con.close()
        if OS == "Darwin":
            pl = os.path.join(h, "Library/Safari/Downloads.plist")
            try:
                with open(pl, "rb") as f: d = plistlib.load(f)
                for e in d.get("DownloadHistory", []):
                    nm = os.path.basename(e.get("DownloadEntryPath", "")); sc, why = s.want.score(nm, None, None)
                    if sc >= THRESH and e.get("DownloadEntryURL"): s.redownload.append((sc, nm, e["DownloadEntryURL"], "", why))
            except Exception:
                pass
    s.note("apps", len(s.redownload), "Things you downloaded and can download again")

CHROME_MAGIC = bytes.fromhex("305c72a71b6dfbfc"); CHROME_EOF = bytes.fromhex("d8410d97456ffaf4")

def cache_url(path):
    """Just the address a cache entry came from, without reading the whole entry (caches hold gigabytes)."""
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
            if head[:8] == CHROME_MAGIC and len(head) >= 24:
                urls = re.findall(r"https?://\S+", head[20:20 + struct.unpack("<I", head[12:16])[0]].decode("latin-1")); return urls[-1] if urls else None
            size = f.seek(0, 2)
            if size <= 8: return None
            f.seek(size - 4); off = struct.unpack(">I", f.read(4))[0]
            if not 0 < off < size: return None
            f.seek(off); m = re.search(rb"(?:^|[,:])(https?://[\x21-\x7e]{3,2000}?)\x00", f.read(1 << 20))
            return m.group(1).decode("latin-1") if m else None
    except (OSError, struct.error):
        return None

def cache_entry(path):
    """(url, body) from a Chrome/Edge (simple cache) or Firefox (cache2) entry file."""
    try:
        with open(path, "rb") as f: data = f.read(60_000_000)
    except OSError:
        return None, None
    if data[:8] == CHROME_MAGIC and len(data) >= 24:
        kl = struct.unpack("<I", data[12:16])[0]; key = data[20:20 + kl].decode("latin-1", "replace")
        urls = re.findall(r"https?://\S+", key); body = data[20 + kl:]; e = body.find(CHROME_EOF)
        body = body[:e] if e >= 0 else body
        return (urls[-1] if urls else None), body
    if len(data) > 8:
        off = struct.unpack(">I", data[-4:])[0]
        if 0 < off < len(data):
            meta = data[off:]; m = re.search(rb"(?:^|[,:])(https?://[\x21-\x7e]{3,2000}?)\x00", meta)
            if m: return m.group(1).decode("latin-1"), data[:off]
    return None, None

def browser_caches(s, hs):
    if not s.want.words: s.places.append(("apps", "Pages and files kept by browsers: not searched without a word from the name")); return
    found = 0
    for h in hs:
        for base in browser_profiles(h)[2]:
            if not os.path.isdir(base): continue
            for e in s.walk(base, depth=6, skip=set(), cap=60_000):
                try: nm = urllib.parse.unquote(os.path.basename(urllib.parse.urlparse(cache_url(e.path) or "").path))
                except ValueError: continue                  # a broken address
                if not nm or s.want.name_score(nm)[0] < 0.45: continue
                url, body = cache_entry(e.path)
                if not url or not body or not os.path.exists(e.path): continue
                k = magic_kind(body[:65536])
                if k is None and body[:2] == b"\x1f\x8b":
                    try: body = zlib.decompressobj(31).decompress(body, 200_000_000); k = magic_kind(body[:65536])
                    except zlib.error: pass
                if k and not os.path.splitext(nm)[1]: nm += "." + k
                sc, why = s.want.score(nm, e.stat().st_mtime, k)
                if sc >= THRESH and len(body) > 200:
                    found += 1
                    s.keep(data=body, section="apps", name=nm, source="browser cache", orig=url, score=sc * 0.95, why=why + "; copy the browser kept", mtime=e.stat().st_mtime)
    s.note("apps", found, "Pages and files kept by browsers")

def app_copies(s, hs, roots):
    for h in hs:
        for label, folder, content in app_places(h):
            if s.time_left() < 0: break
            if os.path.isdir(folder):
                n = s.search(folder, "apps", label, content=content, skip={".git"}, depth=10, here=label.startswith(("cloud folder", "iCloud Drive")))
                s.note("apps", n, label[0].upper() + label[1:])
    before = len(s.found); name_patterns(s, roots)
    s.note("apps", len(s.found) - before, "Your own folders (similar names, backup and temporary copies)")
    thumbnails(s, hs)
    downloads(s, hs)
    browser_caches(s, hs)

# ----------------------------------------------------------------------------------------- 3 swap and memory

def memory_files():
    out = []
    if OS == "Windows":
        for L in "CDEFGHIJKLMNOPQRSTUVWXYZ":
            for n in ("pagefile.sys", "swapfile.sys", "hiberfil.sys"):
                p = f"{L}:\\{n}"
                if os.path.exists(p): out.append(p)
    elif OS == "Darwin":
        out += sorted(glob.glob("/private/var/vm/swapfile*")) + [p for p in ["/private/var/vm/sleepimage"] if os.path.exists(p)]
    else:
        try:
            for line in open("/proc/swaps").read().splitlines()[1:]:
                out.append(line.split()[0])
        except OSError:
            pass
        rc, txt = run(["lsblk", "-rno", "PATH,FSTYPE"], 30)
        for line in txt.splitlines():
            p = line.split()
            if len(p) == 2 and p[1] == "swap" and p[0] not in out: out.append(p[0])
        for pat in ("/mnt/*/", "/media/*/*/", "/mnt/"):           # a Windows drive opened from a rescue system
            for n in ("pagefile.sys", "swapfile.sys", "hiberfil.sys"):
                out += [p for p in glob.glob(pat + n) if p not in out]
    return out

def looks_encrypted(sample):
    if len(sample) < 65536: return False
    counts = [0] * 256
    for c in sample[:65536]: counts[c] += 1
    return max(counts) < 65536 / 256 * 1.6 and counts[0] < 600

def carve_memory(s, path, deadline):
    label = os.path.basename(path)
    try:
        f = open(path, "rb", buffering=0)
    except OSError:
        if OS == "Windows" and path.lower().endswith(("pagefile.sys", "hiberfil.sys", "swapfile.sys")):
            s.skipped(f"{label}, where Windows parks memory (Windows is using it)")
        else:
            s.skipped(f"{label}, where the computer parks memory " + ("(the system keeps it closed)" if is_admin() else "(needs administrator rights)"))
        return
    with f:
        f.seek(0, 2); total = f.tell(); f.seek(0)
        head = f.read(1 << 20); samples = [head]
        for frac in (0.25, 0.5, 0.75):
            f.seek(int(total * frac)); samples.append(f.read(65536))
        if label.lower() == "hiberfil.sys" and head[:4].lower() in (b"hibr", b"wake", b"rstr"):
            s.places.append(("memory", f"{label}: Windows compresses this file, so only some pieces can be found"))
        if all(looks_encrypted(x) for x in samples):
            s.places.append(("memory", f"{label}: scrambled by the system, so nothing in it can be read")); return
        words = [w.encode() for w in dict.fromkeys(s.want.raw)]
        CH = 8 << 20; pos = 0; files = texts = 0; snip = []
        tpath = os.path.join(s.out, SECT["memory"], f"Text pieces from {safe_name(label)}.txt")
        while pos < total and time.time() < deadline:
            s.tick(f"{human(pos)} of {human(total)} in {label}")
            f.seek(pos); buf = f.read(CH + 65536)
            if not buf: break
            for sig, kind in SIGS:
                if kind in ("jpg", "png") and not s.want.wants_pictures(): continue
                i = buf.find(sig)
                while 0 <= i < CH and files < 300 and time.time() < deadline:
                    b = carve_one(f, pos + i, kind, total); here = i
                    if b:
                        i += len(b) - 1                      # not again for every picture or part inside it
                        if kind in ("jpg", "png"):
                            if s.unnamed < 600 and s.keep(data=b, section="unnamed", name=f"{label} {pos + here}.{kind}"): s.unnamed += 1; files += 1
                        else:
                            k = magic_kind(b[:65536]) or kind; text = doc_text(data=b)
                            sc, why = s.want.score(f"_.{k}", None, k, text)
                            if sc >= THRESH and s.keep(data=b, section="memory", name=f"found in {label} at {pos + here}.{k}", source=f"{label} (memory)",
                                                     orig="", score=sc * 0.9, why=why + "; may be incomplete"):
                                files += 1
                    i = buf.find(sig, i + 1)
            if words:
                low = buf[:CH + 4096].lower()
                for w in words:
                    for step, pat in ((1, w), (2, w.decode().encode("utf-16-le"))):
                        i = low.find(pat)
                        while 0 <= i < CH and texts < 2000 and time.time() < deadline:
                            t = expand_text(buf, i, step).strip()
                            if len(t) >= 40:
                                hsh = hashlib.sha1(t.encode("utf-8", "replace")).hexdigest()
                                if hsh not in s.hashes:
                                    s.hashes.add(hsh); snip.append(f"--- at byte {pos + i} ---\n{t}\n"); texts += 1
                            i = low.find(pat, i + max(len(pat), 200))
            pos += CH
        if snip:
            os.makedirs(os.path.dirname(tpath), exist_ok=True)
            with open(tpath, "w", encoding="utf-8") as o:
                o.write(f"Readable text found in {label} that contains your words. These are pieces of what was in the\n"
                        f"computer's memory: they may be from the lost file, from an older version, or from something else.\n\n")
                o.write("\n".join(snip))
            s.snippets += texts
            s.found.append({"score": 0.5, "file": tpath, "source": f"{label} (memory)", "original": "", "section": "memory",
                            "why": f"{texts} piece(s) of text containing your words", "size": os.path.getsize(tpath), "date": ""})
        if pos < total: s.skipped(f"the last {human(total - pos)} of {label} (time ran out)")
        s.note("memory", files + texts, f"Pieces of files and text in {label}")

def memory(s):
    files = memory_files()
    if not files: s.places.append(("memory", "This computer parks no memory on the drive")); return
    share = max(60, s.time_left() / (2 if s.args.carve else 1)) / len(files)
    for p in files:
        if s.time_left() < 0: break
        carve_memory(s, p, time.time() + share)

# ------------------------------------------------------------------------------------------- 4 free space

# PhotoRec's own names for file families (anything else would make PhotoRec reject the whole command)
PR_TYPES = {"docx": "zip", "xlsx": "zip", "pptx": "zip", "odt": "zip", "ods": "zip", "odp": "zip", "zip": "zip", "docm": "zip",
            "xlsm": "zip", "pptm": "zip", "epub": "zip", "doc": "doc", "xls": "doc", "ppt": "doc", "msg": "doc",
            "mp4": "mov", "m4v": "mov", "mov": "mov", "3gp": "mov", "heic": "mov", "heif": "mov", "m4a": "mov",
            "jpg": "jpg", "jpeg": "jpg", "png": "png", "gif": "gif", "bmp": "bmp", "tif": "tif", "tiff": "tif", "dng": "tif",
            "cr2": "tif", "nef": "tif", "arw": "tif", "pdf": "pdf", "txt": "txt", "md": "txt", "csv": "txt", "rtf": "rtf",
            "mp3": "mp3", "wav": "riff", "avi": "riff", "mkv": "mkv", "rar": "rar", "7z": "7z", "gz": "gz", "psd": "psd"}

def find_photorec(stick):
    names = ["photorec_win.exe"] if OS == "Windows" else ["photorec", "photorec_static"]
    sub = {"Windows": "Windows", "Darwin": "Mac"}.get(OS, "Linux")
    for n in names:
        hit = glob.glob(os.path.join(stick, "Tools", sub, "**", n), recursive=True)
        if hit: return hit[0]
    for n in names:
        if shutil.which(n): return shutil.which(n)
    return None

def free_space(s, dev):
    pr = find_photorec(s.stick)
    if not pr: s.skipped("the drive's empty space (PhotoRec isn't on this stick or computer)"); return
    if not is_admin(): s.skipped("the drive's empty space (needs administrator rights)"); return
    dest = os.path.join(s.out, SECT["free"]); os.makedirs(dest, exist_ok=True)
    fams = sorted({PR_TYPES[t] for t in s.want.types if t in PR_TYPES})
    opts = "fileopt,everything,disable," + ",".join(f"{t},enable" for t in fams) if fams else "fileopt,everything,enable"
    say("  This can take hours on a big drive. The drive is only read.")
    d = dev
    if OS == "Windows" and re.fullmatch(r"[A-Za-z]:", dev): d = "\\\\.\\" + dev
    rc, _ = run([pr, "/log", "/d", os.path.join(dest, "f"), "/cmd", d, f"options,paranoid,{opts},freespace,search"], timeout=48 * 3600)
    hits = []; total = 0
    for e in s.walk(dest, skip=set()):
        if e.name in ("report.xml", "photorec.log"): continue
        total += 1; st = e.stat()
        text = doc_text(e.path) if s.want.words and st.st_size < 30_000_000 else None
        sc, why = s.want.score(e.name, st.st_mtime, kind_of(e.path), text)
        if sc >= THRESH: hits.append((sc, e.path, why, st))
    if rc != 0 and not total: s.skipped(f"the empty space of {dev} (PhotoRec couldn't read it)"); return
    hits.sort(key=lambda h: -h[0])
    for sc, p, why, st in hits[:s.top]:
        s.found.append({"score": round(sc * 0.9, 3), "file": p, "source": "free space on " + dev + " (PhotoRec)", "original": "",
                        "why": why + "; names are usually lost here", "section": "free", "size": st.st_size, "date": ""})
    s.place("free", f"Empty space of {dev}: {many(total, 'file')} rescued, {many(len(hits), 'match')}. All of them are in the folder '{SECT['free']}'")

# --------------------------------------------------------------------------------------------- 5 checking & repair

def check_and_repair(path, out_folder, ref=None, find_ref_in=None):
    """Repair a damaged file into out_folder. Returns (list of (new file, kind of output), notes, broken?)."""
    k = kind_of(path); stem, ext = os.path.splitext(os.path.basename(path)); made = []; notes = []
    stem = re.sub(r" \((?:(?:version|deleted) [^)]*|repaired)\)$", "", stem)
    try: size = os.path.getsize(path)
    except OSError: return made, ["couldn't be read"], False
    broken = False
    if k == "jpg" or ext.lower() in (".jpg", ".jpeg"):
        f, mm = open_map(path)
        try:
            if jpeg_ok(mm): return made, ["photo looks fine"], False
            broken = True
            if ref is None and find_ref_in: ref = find_reference_photo(find_ref_in)
            refb = open(ref, "rb").read() if ref else None
            fixed, r = repair_jpeg(mm, refb)
        finally:
            if f: mm.close(); f.close()
        if fixed:
            out = unique_path(out_folder, f"{stem} (repaired).jpg")
            with open(out, "wb") as o: o.write(fixed)
            made.append((out, "repaired")); notes += r
            if ref: notes.append("header taken from " + os.path.basename(ref))
        else:
            notes.append(r)
    elif k in ZIPDOCS or ext.lower().lstrip(".") in ZIPDOCS:
        if zip_ok(path): return made, ["file structure looks fine"], False
        broken = True
        out, r = repair_zip(path, out_folder, stem, ext or "." + k)
        if out: made.append((out, "repaired"))
        notes += r
    elif k == "pdf":
        f, mm = open_map(path)
        try: good = pdf_ok(mm)
        finally:
            if f: mm.close(); f.close()
        if good: return made, ["PDF structure looks fine"], False
        broken = True
        out, r = repair_pdf(path, out_folder, stem)
        if out: made.append((out, "repaired"))
        notes += r
    elif k in ("mp4", "mov") or ext.lower() in (".mp4", ".mov", ".m4v", ".3gp"):
        if mp4_ok(path) and not ref: return made, ["video structure looks fine"], False
        broken = True
        if ref is None and find_ref_in:                   # a video next to it that plays: likely the same phone
            folder = os.path.dirname(os.path.abspath(find_ref_in))
            try:
                for n in sorted(os.listdir(folder)):
                    q = os.path.join(folder, n)
                    if os.path.splitext(n)[1].lower() == ext.lower() and os.path.isfile(q) and not os.path.samefile(q, find_ref_in) and mp4_ok(q):
                        ref = q; notes.append("settings taken from " + n); break
            except OSError:
                pass
        out, r = repair_mp4(path, ref, out_folder, stem, ext or ".mp4")
        if out: made.append((out, "repaired"))
        notes += r
    else:
        return made, ["no repair for this kind of file; readable text was salvaged if there was any"], None
    return made, notes, broken

def salvage_text(path, out_folder):
    k = kind_of(path)
    if k in IMG or k in VIDEO or k in AUDIO or k in ("vimswap",): return None, ""
    t = doc_text(path, limit=200_000_000)
    if len(t.strip()) < 20: return None, ""
    stem = os.path.splitext(os.path.basename(path))[0]
    out = unique_path(out_folder, f"{stem} (salvaged text).txt")
    with open(out, "w", encoding="utf-8") as o: o.write(t)
    return out, t

def auto_repair(s):
    """Check every copy found; repair the damaged ones (never touching the copy itself)."""
    if s.look: return
    dest = os.path.join(s.out, SECT["repaired"]); fixed = 0; broken = 0
    for c in list(s.found):
        if c["section"] in ("repaired", "reconstructed") or c["file"].endswith(".txt") or s.time_left() < -300: continue
        orig = c.get("original") or ""
        try:
            made, notes, bad = check_and_repair(c["file"], dest, find_ref_in=orig if os.path.isfile(orig) else None)
        except Exception:
            continue
        if bad:
            broken += 1; c["damaged"] = True; c["why"] += "; damaged: " + "; ".join(notes)
            for m, kind in made:
                fixed += 1
                s.found.append({"score": c["score"], "file": m, "source": "repaired copy of " + os.path.basename(c["file"]), "original": c["original"],
                                "why": "; ".join(notes), "section": "repaired", "size": os.path.getsize(m), "date": c["date"]})
    if broken: s.place("repaired", f"{many(broken, 'copy', 'copies')} of what was found {'is' if broken == 1 else 'are'} damaged. Repaired copies made: {fixed}")

# ------------------------------------------------------------------------------------------------- report

def confidence(sc):
    return "very likely" if sc >= 0.9 else "likely" if sc >= 0.75 else "possible"

def plain_name(c):
    p = (c["original"] or c["file"]) if c.get("here") or c.get("inside") or "$R" in c["file"] else c["file"]
    return p.replace("\\", "/").rstrip("/").split("/")[-1]

def where_is(s, c):
    """Where the person finds this one, in a few words."""
    if c.get("here"): return "still on this computer" + (" but damaged" if c.get("damaged") else "") + ": " + c["file"]
    src = c["source"]; src = ("the " if src.startswith(("Trash", "Recycle Bin")) else "") + src
    if c["section"] in ("repaired", "reconstructed"): return src
    if s.look and not c.get("inside") and c["section"] != "versions": return c["file"]
    return ("in " if s.look else "from ") + src + (" (damaged)" if c.get("damaged") else "")

def shown(s, c):
    """A file in the report: a path inside the results folder, or the full path of one that stayed where it was."""
    return c["file"] if s.look or c.get("here") else os.path.relpath(c["file"], s.out)

def rank(c):
    """Best first; at the same score a whole copy comes before a damaged one, and a saved one before the file that is still there."""
    return c["section"] == "reconstructed", -c["score"], bool(c.get("damaged")), c["section"] == "memory", bool(c.get("here"))

def write_report(s, header, extra=()):
    s.found.sort(key=rank)
    lines = ["Unbrick Deep Recovery  " + NOW.strftime("%Y-%m-%d %H:%M"), "=" * 60] + header + ["", f"What it found, best match first ({len(s.found)})"]
    if not s.found: lines.append("  Nothing that matches. See 'If it isn't here' below.")
    for c in s.found[:400]:
        tag = "GUESS, NOT ORIGINAL" if c["section"] == "reconstructed" else f"{c['score'] * 100:3.0f}%  {confidence(c['score']):11}"
        lines.append(f"  {tag}  {shown(s, c)}")
        lines.append(f"        from: {c['source']}" + (f"  (was {c['original']})" if c.get("original") and c["original"] != c["file"] else ""))
        if c.get("why"): lines.append(f"        why:  {c['why']}")
    if s.missed: lines += ["", "Found, but could not be copied"] + [f"  - {x}" for x in s.missed[:100]]
    if s.places: lines += ["", "Where it looked"] + [f"  - {x}" for _, x in s.places]
    if s.unsearched: lines += ["", "What could not be searched"] + [f"  - {x}" for x in s.unsearched]
    if s.unnamed:
        lines += ["", f"Pictures with unknown names: {s.unnamed} small pictures or previews were found in caches and memory.",
                  f"  They're in the '{SECT['unnamed']}' folder. Look through them: names aren't stored there."]
    if s.redownload:
        lines += ["", "You can download these again (from your browser's download history):"]
        for sc, nm, url, when, why in sorted(s.redownload, key=lambda r: -r[0])[:30]:
            lines.append(f"  {sc * 100:3.0f}%  {nm}  {when}\n        {url}")
    lines += list(extra)
    if any(c["section"] in ("repaired", "reconstructed") for c in s.found): lines += ["", "Labels", "  'repaired' = your file with its broken structure fixed; the picture or text is yours.",
              "  'reconstructed, not original' = a computer guess filled in a missing part. It is NOT recovered data.",
              "  'salvaged text' = the readable words that survived, without layout."]
    lines += ["", "If it isn't here",
              "  - OneDrive, Google Drive, Dropbox and iCloud keep deleted files online for 30 days or more: check the",
              "    Recycle bin / Trash / Deleted files page on their website, and 'Version history' for overwritten files.",
              "  - Email: if you ever sent or received the file, it is still in your mail.",
              "  - Run it again with fewer or different words, or without a date.",
              "  - Stop using the drive the file was on: every new file can overwrite what is left of it.",
              "", "Nothing on the computer was changed. " + ("Nothing was copied: the list above says where each one is." if s.look else
                                                             "Files with a full path are still where they were; the others are copies in this folder.")]
    os.makedirs(s.out, exist_ok=True)
    with open(os.path.join(s.out, "report.txt"), "w", encoding="utf-8") as f: f.write("\n".join(lines) + "\n")
    with open(os.path.join(s.out, "report.json"), "w", encoding="utf-8") as f:
        json.dump({"folder": s.out, "found": s.found, "places": [t for _, t in s.places], "unnamed_pictures": s.unnamed,
                   "redownload": [{"name": r[1], "url": r[2], "date": r[3], "score": r[0]} for r in s.redownload]}, f, indent=1)

def cleanup(s):
    for mp in reversed(s.mounts):
        rc, _ = run(["umount", mp], 60) if OS != "Windows" else (0, "")
        if rc != 0 and OS == "Darwin": run(["diskutil", "unmount", mp], 60)
    for d in (s.mnt, s.work):
        if not os.path.isdir(d): continue
        busy = any(os.path.ismount(os.path.join(d, x)) for x in os.listdir(d)) if d == s.mnt else False
        if busy: say("  Note: an earlier version is still open read-only; restarting the computer closes it."); continue
        shutil.rmtree(d, ignore_errors=True)

# --------------------------------------------------------------------------------------------------- commands

def cmd_snapshots(args):
    say("Looking for earlier versions of your files. Nothing is changed.")
    snaps = list_snapshots()
    for r in REFUSED: say(f"Couldn't look at {r}.")
    if not snaps:
        say("This computer keeps no earlier versions of your files" + (" that can be seen without administrator rights." if not is_admin() else ".")); return 1
    for label, kind, info in snaps[:20]: say("  " + label)
    if len(snaps) > 20: say(f"  and {len(snaps) - 20} older ones")
    say(f"This computer keeps {many(len(snaps), 'earlier version')} of its files. Search for a file by name and Deep Recovery looks through them.")
    return 0

def searched_drives(roots):
    """The physical drives being searched: copies must never be saved on these."""
    out = set()
    for p in roots + ([os.environ.get("SystemDrive", "C:") + "\\"] if OS == "Windows" else [] if RESCUE else ["/"]): out |= drives_of(p)
    return out

def save_folder(args, stick, theirs):
    """Where the copies go: (folder or None, a reason to stop or None). None, None = no safe place, so only list."""
    want = getattr(args, "save_to", None)
    if want:
        want = os.path.abspath(want)
        if not os.path.isdir(want): return None, "The drive to save on wasn't found. Check it is plugged in and pick it again."
        d = drives_of(want)
        if d & theirs or not drive_known(want, d):
            return None, "Copies can't be saved there, because your files were on that same drive or Unbrick can't tell. Pick another USB stick or external drive."
        return (want if os.path.basename(want).lower() in ("recovered", SAVE.lower()) else folder_in(want, SAVE) or os.path.join(want, SAVE)), None
    mine = drives_of(stick); unsure = any(x.startswith("st_dev:") for x in mine) and not drive_known(stick, mine)
    if not mine & theirs and not unsure and os.access(stick, os.W_OK): return os.path.join(stick, "Recovered"), None
    return next((x["chosen"] for x in places(theirs) if x["chosen"]), None), None

def how_to_save(theirs, what):
    """The one next step when there is nowhere safe to save yet."""
    p = next(iter(places(theirs)), None)
    return (f'{what}, make a new folder called "{SAVE}" on {p["name"]} ({human(p["free"])} free) and try again. Use a different drive if the file was on that one.' if p else
            f'{what}, plug in a USB stick or external drive that the file was not on, make a new folder on it called "{SAVE}" and try again.')

def cmd_places(args):
    ps = places(searched_drives(homes()))
    if args.json: say(json.dumps(ps)); return 0 if ps else 1
    for p in ps: say(f"  {p['name']}: {human(p['free'])} free" + ("  (copies are saved here)" if p is ps[0] and p["chosen"] else ""))
    if ps and ps[0]["chosen"]: say(f"Copies are saved on {ps[0]['name']}.")
    else: say(how_to_save(searched_drives(homes()), "To choose where copies are saved"))
    return 0 if ps else 1

def finish(s, theirs):
    """The answer, most important first, ending with one line that says what to do next."""
    for x in s.missed[:5]: say(f"  WARNING: {x}, so it wasn't copied")
    if len(s.missed) > 5: say(f"  WARNING: and {len(s.missed) - 5} more that couldn't be copied, listed in the report")
    files = [c for c in s.found if c["section"] not in ("reconstructed", "memory") or not c["file"].endswith(".txt")]
    if files:
        say(""); say("Best matches")
        for c in files[:5]: say(f"  {confidence(c['score']):11}  {plain_name(c)}, {human(c['size'])}{', dated ' + c['date'][:10] if c['date'] else ''}, {where_is(s, c)}")
        if len(files) > 5: say(f"  and {len(files) - 5} more in the report")
    if s.unsearched: say("Not searched: " + "; ".join(s.unsearched[:4]) + ("; and more, listed in the report" if len(s.unsearched) > 4 else "") + ".")
    report = os.path.join(s.out, "report.txt"); say(f"Full report: {report}"); say("")
    if files:
        b = files[0]; name = plain_name(b); sure = confidence(b["score"]); saved = sum(not c.get("here") for c in files)
        if b.get("here"): return say(f'The best match, "{name}" ({sure}), is still on this computer. Open it there and check it: {b["file"]}')
        if not s.look: return say((f'Found {saved} copies. Open "{name}" ({sure}) first' if saved > 1 else f'Found 1 copy, "{name}" ({sure}). Open it') +
                                  f' and check it{", as part of it is damaged" if b.get("damaged") else ""}. It is in: {os.path.dirname(b["file"])}')
        bin_ = next((x for x in ("Trash", "Recycle Bin") if b["source"].startswith(x)), None)
        if bin_: return say(f'The best match, "{name}" ({sure}), is in the {bin_}. Open the {bin_}, find it there and put it back.')
        return say(f'Found {many(saved, "copy", "copies")}{", the best is" if saved > 1 else ":"} "{name}" ({sure}). Nothing was saved yet, because saving on this drive could overwrite what you lost. ' + how_to_save(theirs, "To save them"))
    if s.found: return say(f"No whole file was found, only pieces of text with your words in them. Read them here: {s.found[0]['file']}")
    if s.redownload:
        r = max(s.redownload, key=lambda x: x[0]); return say(f'No copy was found, but you can download "{r[1]}" again from {r[2]}')
    if s.unnamed: return say(f"No file with that name was found, but {many(s.unnamed, 'small picture')} without a name turned up. Look through them in: {os.path.join(s.out, SECT['unnamed'])}")
    deeper = "" if s.args.carve else " The drive's empty space was not searched." + (" Recover files in Unbrick does that." if OS != "Windows" else "")
    say("Nothing that matches was found. Next, look on the website of OneDrive, Google Drive, Dropbox or iCloud if you use one: they keep deleted files for about 30 days." + deeper)

def cmd_search(args):
    stick = find_stick(args.stick)
    try:
        want = Want(args.name or "", args.type or "", args.date or "")
    except ValueError:
        say("That date wasn't understood. Use a form like 2026-11, 2026-11-15, 'last week' or '3 days ago'."); return 2
    if not want.anything():
        say("Type at least two letters of the file's name, so Deep Recovery knows what to look for. (Or give the kind of file with --type, or roughly when with --date.)"); return 2
    where = [os.path.abspath(w) for w in (args.where or []) if w]
    for w in where:
        if not os.path.isdir(w): say(f"The folder {w} wasn't found. Check the name and try again."); return 2
    if args.carve and not os.path.exists(args.carve) and not re.fullmatch(r"[A-Za-z]:|\\\\\.\\\w+", args.carve):
        say(f"The drive {args.carve} wasn't found. Pick one from the drive list and try again."); return 2
    desc = " ".join(x for x in [f'"{want.text}"' if want.text else "", f"type {want.typetext}" if want.typetext else "",
                                f"dated around {want.whentext}" if want.when else ""] if x)
    say(f"Looking for {desc}. Your computer is only read, never changed.")
    hs = homes()
    if RESCUE:                                               # not the stick's own system, but the computer's drives
        hs = [h for h in hs if h.startswith(("/mnt/", "/media/", "/run/media/"))]
        if not hs and not where and not args.carve:
            say("This computer's own drive isn't open yet, so there is nothing to search. Open it in the file manager and search again, or use Recover files, which reads the drive itself."); return 1
    roots = where or hs
    # never write to the drive being recovered
    theirs = searched_drives(roots + hs) | (whole_disks(args.carve) if args.carve else set())
    folder, stop = save_folder(args, stick, theirs)
    if stop: say(stop); return 1
    if args.carve and not folder:
        say("Searching a drive's empty space needs somewhere else to save, or it could overwrite your files. " + how_to_save(theirs, "To search it")); return 1
    if args.carve and not (drive_known(os.path.dirname(folder), drives_of(os.path.dirname(folder))) and (OS != "Windows" or any(x.startswith("disk") for x in whole_disks(args.carve)))):
        say("Unbrick can't tell which physical drive it would save to, and saving on the drive being searched could overwrite your files. "
            "Run Deep Recovery from the Unbrick stick."); return 1
    look = not folder                                        # saving anything here could land on top of the deleted file
    folder = folder or os.path.join(stick, "Recovered")
    fresh = not os.path.isdir(folder)
    try:
        try: s = Session(stick, want, args, folder)
        except OSError:
            if not look: raise
            s = Session(stick, want, args, tempfile.mkdtemp(prefix="unbrick-"))      # only a short list is written
    except OSError:
        say(f"Couldn't save in {folder}. Check that drive isn't locked or full (or was set up by another user), then try again."); return 1
    s.look = look
    say("Nothing is copied for now: this is the drive your files were on, and saving here could overwrite them." if look else f"Copies are saved in {s.out}")
    todo = [("the Trash and earlier versions" if OS != "Windows" else "the Recycle Bin and earlier versions", lambda: (trash(s, hs), file_history(s), earlier(s, roots))),
            ("copies kept by apps, browsers and cloud folders", lambda: app_copies(s, hs, roots))]
    if not args.no_memory and not look: todo.append(("memory the computer parked on the drive", lambda: memory(s)))
    if args.carve: todo.append(("the drive's empty space", lambda: free_space(s, args.carve)))
    try:
        for i, (title, fn) in enumerate(todo, 1):
            say(f"[{i}/{len(todo)}] Looking in {title}")
            if s.time_left() < 0: s.skipped(title + " (time ran out)"); continue
            try: fn()
            except Exception:
                if os.environ.get("UNBRICK_DEBUG"): raise
                s.skipped(f"part of {title} (something went wrong there)")
        if s.found and not look:
            say("Checking what was found for damage")
            try: auto_repair(s)
            except Exception: s.skipped("the check for damaged copies (something went wrong there)")
    except KeyboardInterrupt:
        s.skipped("everything after the moment it was stopped"); write_report(s, [f"Looking for: {desc}"]); give_back(folder if fresh else s.out)
        say(f"Stopped. Nothing on the computer was changed. What was found so far is listed in {os.path.join(s.out, 'report.txt')}"); return 130
    finally:
        cleanup(s)
    if look and not args.no_memory: s.skipped("memory the computer parked on the drive (that needs another drive to save on)")
    if not args.carve: s.places.append(("free", "The drive's empty space was not searched" + (": 'Recover files' in Unbrick does that" if OS != "Windows" else "")))
    write_report(s, [f"Looking for: {desc}", f"Searched: {', '.join(roots)}"]); give_back(folder if fresh else s.out)
    finish(s, theirs)
    return 0 if s.found or s.unnamed or s.redownload else 1

def earlier(s, roots):
    with s.share(0.5): earlier_versions(s, roots)

def cmd_repair(args):
    src = os.path.abspath(args.file)
    if not os.path.isfile(src): say("That file wasn't found. Check the name and try again."); return 2
    if args.reference and not os.path.isfile(args.reference): say("The reference file wasn't found. Check the name and try again."); return 2
    region = None
    if args.region:
        try:
            region = [int(x) for x in args.region.split(",")]; assert len(region) == 4 and region[2] > 0 and region[3] > 0
        except (ValueError, AssertionError):
            say("--region needs four numbers: X,Y,WIDTH,HEIGHT in pixels, for example 0,600,800,200."); return 2
    stick = find_stick(args.stick)
    folder, stop = save_folder(args, stick, drives_of(src))
    if stop: say(stop); return 1
    if not folder and os.path.isdir(stick) and drives_of(stick) & drives_of(src):
        say("Unbrick is on the same drive as this file, and saving here could overwrite what's left of it. " + how_to_save(drives_of(src), "To repair it")); return 1
    fresh = not os.path.isdir(folder or "/")
    try:
        if not folder: raise OSError
        s = Session(stick, Want(), argparse.Namespace(max_minutes=600, max_files=50), folder); out = s.out
    except OSError:
        say("The stick can't be written to. Check it's plugged in and isn't locked or full (or was set up by another user), then try again."); return 1
    dest = os.path.join(out, SECT["repaired"]); work = os.path.join(out, "_work")
    say(f"Repairing {os.path.basename(src)} (the original is only read, never changed)...")
    made, notes, broken = [], [], None
    try:
        try: made, notes, broken = check_and_repair(src, dest, ref=args.reference, find_ref_in=None)
        except OSError as e:
            shutil.rmtree(dest, ignore_errors=True)          # our own half-written copy, in the folder made for this run
            say("  The stick is full. Free some space on it and try again." if e.errno == 28 else "  Part of this file or the stick couldn't be read or written."); return 1
        except (struct.error, ValueError, IndexError, TypeError, RecursionError, MemoryError):
            shutil.rmtree(dest, ignore_errors=True); notes, broken = ["it is too badly damaged to rebuild"], True
        if broken is False and not args.ai: say("  " + "; ".join(notes))
        for m, kind in made:
            s.found.append({"score": 1.0, "file": m, "source": "repair of " + os.path.basename(src), "original": src,
                            "why": "; ".join(notes), "section": "repaired", "size": os.path.getsize(m), "date": ""})
        if broken: say("  " + "; ".join(notes))
        if broken is False:                                 # healthy: nothing to salvage (the AI step may still want the text)
            t_out, text = None, (doc_text(src, limit=200_000_000) if args.ai and kind_of(src) not in IMG else "")
        else:
            t_out, text = salvage_text(src, dest)
        if t_out:
            s.found.append({"score": 1.0, "file": t_out, "source": "readable text of " + os.path.basename(src), "original": src,
                            "why": "the words that survived, without layout", "section": "repaired", "size": os.path.getsize(t_out), "date": ""})
            say(f"  Saved the readable text: {os.path.basename(t_out)}")
        if args.ai:
            k = kind_of(made[0][0] if made else src); stem = os.path.splitext(os.path.basename(src))[0]
            rdir = os.path.join(out, SECT["reconstructed"])
            if k in IMG or k in ("bmp",):
                r, msg = reconstruct_image(made[0][0] if made else src, rdir, stem, work, region)
                say("  " + ("Saved a reconstruction (a guess, clearly labelled): " + os.path.basename(r) + ". " + msg if r else msg))
                if r: s.found.append({"score": 0.0, "file": r, "source": "computer guess", "original": src, "why": msg + " (NOT original)",
                                      "section": "reconstructed", "size": os.path.getsize(r), "date": ""})
            elif text:
                r, msg = ai_text_suggest(stick, text, rdir, stem, work)
                say("  " + msg)
                if r: s.found.append({"score": 0.0, "file": r, "source": "offline AI guess", "original": src, "why": msg + " (NOT original)",
                                      "section": "reconstructed", "size": os.path.getsize(r), "date": ""})
            else:
                say("  The AI step works on pictures and documents with readable text; nothing to fill here.")
    finally:
        shutil.rmtree(work, ignore_errors=True)
        for d, _, _ in sorted(os.walk(out), key=lambda x: -len(x[0])):   # leave no empty folders behind
            try: os.rmdir(d)
            except OSError: pass
        if os.path.isdir(folder): give_back(folder if fresh else out)
    if not s.found:
        if broken:                                  # the reason was printed just above
            say("Couldn't repair this file. Try Deep Recovery to look for another copy of it.")
        elif broken is None and not args.ai:
            say("Unbrick can't repair this kind of file and found no readable text in it. Try Deep Recovery to look for another copy.")
        return 1 if (broken is not False or args.ai) else 0
    write_report(s, [f"Repairing: {src}"] + ([f"Reference: {os.path.abspath(args.reference)}"] if args.reference else []))
    give_back(out)
    say(f"Saved in {out}. The original file was not changed.")
    return 0

class Parser(argparse.ArgumentParser):
    def error(self, message):
        say("That wasn't understood. Example: deeprecover.py --name \"holiday photos\" --type jpg --date 2026-08"); sys.exit(2)

def _stop(signum, frame):
    raise KeyboardInterrupt          # so read-only snapshot mounts are closed on the way out

def main(argv):
    import signal
    for sig in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, sig):
            try: signal.signal(getattr(signal, sig), _stop)
            except (ValueError, OSError): pass
    if hasattr(sys.stdout, "reconfigure"):
        try: sys.stdout.reconfigure(errors="replace")
        except (ValueError, OSError): pass
    if argv[:1] == ["snapshots"]: return cmd_snapshots(None)
    if argv[:1] == ["places"]: return cmd_places(argparse.Namespace(json="--json" in argv))
    if argv[:1] in (["repair"], ["reconstruct"]):
        p = Parser(prog="deeprecover.py repair")
        p.add_argument("file"); p.add_argument("--reference"); p.add_argument("--ai", action="store_true")
        p.add_argument("--region"); p.add_argument("--stick"); p.add_argument("--save-to")
        a = p.parse_args(argv[1:])
        if argv[0] == "reconstruct": a.ai = True
        return cmd_repair(a)
    p = Parser(prog="deeprecover.py")
    p.add_argument("--name", default=""); p.add_argument("--type", default=""); p.add_argument("--date", default="")
    p.add_argument("--where", action="append"); p.add_argument("--carve"); p.add_argument("--stick"); p.add_argument("--save-to")
    p.add_argument("--no-memory", action="store_true"); p.add_argument("--max-minutes", type=float, default=30)
    p.add_argument("--max-files", type=int, default=100)
    return cmd_search(p.parse_args(argv))

if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        say("Stopped. Nothing on the computer was changed."); sys.exit(130)
    except Exception:
        if os.environ.get("UNBRICK_DEBUG"): raise
        say("Deep Recovery hit a problem it didn't expect and stopped. Nothing on the computer was changed; "
            "try again, or run it from the stick on another computer."); sys.exit(1)
