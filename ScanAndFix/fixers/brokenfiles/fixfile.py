#!/usr/bin/env python3
"""Unbrick: repair broken files.

    python3 fixfile.py <file or folder> [...]      repair (the original is never changed)
    python3 fixfile.py --check <file or folder>    only say what's damaged, write nothing
    python3 fixfile.py --scan [folder ...]         automatic scan: look in the usual places (Documents, Desktop,
                                                   Pictures, Movies/Videos, Music, Downloads), repair what's broken
    python3 fixfile.py --undo [last|all]           move the repaired copies made by the last run (or every run)
                                                   to the stick's Quarantine/ folder (nothing is deleted)
    python3 fixfile.py --restore <quarantine folder>   put quarantined copies back where they were

Options: --ref <good file>   a good video/photo from the same camera (needed for videos with no index)
         --out <folder>      save repaired copies here instead of next to the originals
         --force             repair again even if an earlier run already made a repaired copy
         --json              one JSON object per file instead of sentences
         --limit-seconds N   (scan) stop looking after N seconds (default 300)

What it repairs (the type is read from the file's contents, not its name):
  Office (docx/xlsx/pptx), OpenDocument (odt/ods/odp), EPUB, ZIP, 7z, RAR, PDF, JPEG, PNG, MP4/MOV,
  MP3, WAV, SQLite databases, text files with mixed encodings. A file that is 0 bytes or all zeros
  cannot be repaired: the data is no longer in it (Deep Recovery may find an earlier copy).

Every result is written next to the original as "<name> (repaired).<ext>". The original is only read.
Lines starting "BROKENFILES:" are for the Scan & Fix app; everything else is for people.
"""
import json, os, re, stat, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from bf_common import Outcome, Plain, NeedsTool, STICK, cloud_only, human, pct, plain_error, debug_trace  # noqa: E402

VERSION = "1.0"
KIND_NAMES = {
    "docx": "Word document", "xlsx": "Excel spreadsheet", "pptx": "PowerPoint presentation",
    "odf": "OpenDocument file", "epub": "e-book (EPUB)", "zip": "ZIP archive", "7z": "7-Zip archive",
    "rar": "RAR archive", "pdf": "PDF", "jpeg": "JPEG photo", "png": "PNG picture", "mp4": "video (MP4/MOV)",
    "mp3": "MP3 audio", "wav": "WAV audio", "sqlite": "SQLite database", "text": "text file",
    "empty": "empty file", "zeros": "file full of zeros",
}
EXT_HINT = {
    ".docx": "docx", ".docm": "docx", ".dotx": "docx", ".xlsx": "xlsx", ".xlsm": "xlsx", ".pptx": "pptx",
    ".odt": "odf", ".ods": "odf", ".odp": "odf", ".odg": "odf", ".epub": "epub", ".zip": "zip", ".jar": "zip",
    ".apk": "zip", ".7z": "7z", ".rar": "rar", ".pdf": "pdf", ".jpg": "jpeg", ".jpeg": "jpeg", ".jpe": "jpeg",
    ".png": "png", ".mp4": "mp4", ".mov": "mp4", ".m4v": "mp4", ".m4a": "mp4", ".3gp": "mp4", ".lrv": "mp4",
    ".mp3": "mp3", ".wav": "wav", ".sqlite": "sqlite", ".sqlite3": "sqlite", ".db": "sqlite", ".txt": "text",
    ".csv": "text", ".md": "text", ".log": "text", ".srt": "text", ".tex": "text", ".html": "text",
    ".htm": "text", ".xml": "text", ".json": "text", ".ini": "text", ".tsv": "text", ".rtf": "text",
}
DEFAULT_EXT = {"docx": ".docx", "xlsx": ".xlsx", "pptx": ".pptx", "odf": ".odt", "epub": ".epub", "zip": ".zip",
               "7z": ".7z", "rar": ".rar", "pdf": ".pdf", "jpeg": ".jpg", "png": ".png", "mp4": ".mp4",
               "mp3": ".mp3", "wav": ".wav", "sqlite": ".sqlite", "text": ".txt"}
REPAIRED = re.compile(r" \(repaired(?: \d+)?\)(?:\.[^.]*)?$|\(repaired(?: \d+)?\)$")
DEEP = ("Deep Recovery (ScanAndFix/deeprecover.py, or 'Find lost files' in the app) can look for an earlier copy: "
        "Time Machine / shadow copies, the Trash, autosaves and the disk's free space.")


# ---------------------------------------------------------------- what is it?

HEIF = (b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1", b"avif", b"avis", b"crx ")


def _all_zero(path, head):
    """True when every byte is 0x00 (or every byte is 0xFF: erased flash memory)."""
    fill = head[:1]
    if fill not in (b"\x00", b"\xff") or head.strip(fill):
        return False
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                return True
            if b.strip(fill):
                return False


def _mp3_frame_ok(h, i):
    if i + 4 > len(h) or h[i] != 0xFF or (h[i + 1] & 0xE0) != 0xE0:
        return False
    ver = (h[i + 1] >> 3) & 3; layer = (h[i + 1] >> 1) & 3; br = h[i + 2] >> 4; sr = (h[i + 2] >> 2) & 3
    return ver != 1 and layer != 0 and br not in (0, 15) and sr != 3


def looks_text(head):
    if head[:2] in (b"\xff\xfe", b"\xfe\xff") or head[:3] == b"\xef\xbb\xbf":
        return True
    sample = head.replace(b"\x00", b"")
    if len(sample) < 1:
        return False
    if len(head) > 64 and head.count(b"\x00") > len(head) * 0.3 and not (
            head[1::2].count(b"\x00") > len(head) * 0.4 or head[0::2].count(b"\x00") > len(head) * 0.4):
        return False          # binary with lots of zeros, not UTF-16 text
    bad = sum(1 for c in sample if c < 9 or 13 < c < 32 or c == 127)
    return bad <= len(sample) * 0.02


def detect(path):
    """(kind, note). The kind comes from the contents; the name only breaks ties for badly damaged files."""
    size = os.path.getsize(path)
    ext = os.path.splitext(path)[1].lower()
    hint = EXT_HINT.get(ext)
    if size == 0:
        return "empty", ""
    with open(path, "rb") as f:
        head = f.read(1 << 20)
    if _all_zero(path, head):
        return "zeros", ""
    h = head
    if h[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"):
        import bf_zip
        fam, _ = bf_zip.sniff_family(h if h[:4] != b"PK\x07\x08" else h[4:])
        if fam == "zip" and hint in ("docx", "xlsx", "pptx", "odf", "epub"):
            fam = hint
        return fam, ""
    if b"%PDF-" in h[:1024]:
        return "pdf", ""
    if h[:3] == b"\xff\xd8\xff":
        return "jpeg", ""
    if h[:8] == b"\x89PNG\r\n\x1a\n" or (h[1:4] == b"PNG" and b"IHDR" in h[:40]):
        return "png", ("" if h[:8] == b"\x89PNG\r\n\x1a\n" else "damaged signature")
    if h[4:8] == b"ftyp" and h[8:12] in HEIF:
        return "unknown", ""          # iPhone and camera photos use the same container as videos, without a video index
    if h[:4] in (b"RF64", b"BW64", b"\x00\x00\x01\x00", b"\x00\x00\x02\x00", b"\x00\x01\x00\x00") and hint in (None, "wav"):
        return "unknown", ""          # long sound recordings, icons and fonts (which can hold pictures): not checked here
    if h[4:8] in (b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip", b"pnot", b"uuid") and h[:4] != b"\0\0\0\0" \
            or (h[4:8] == b"mdat"):
        return "mp4", ""
    if h[:4] == b"RIFF" and h[8:12] == b"WAVE" or b"WAVEfmt " in h[:64]:
        return "wav", ""
    if h[:3] == b"ID3" or (_mp3_frame_ok(h, 0) and hint == "mp3"):
        return "mp3", ""
    if h[:6] == b"7z\xbc\xaf\x27\x1c":
        return "7z", ""
    if h[:6] == b"Rar!\x1a\x07":
        return "rar", ""
    if h[:16] == b"SQLite format 3\x00":
        return "sqlite", ""
    if _mp3_frame_ok(h, 0) and _mp3_chain(h):
        return "mp3", ""
    # damaged start: look for tell-tale structures further in
    zero_start = len(h) - len(h.lstrip(b"\x00"))
    body = h[:1 << 20]
    clues = []
    if b"PK\x03\x04" in body: clues.append(hint if hint in ("docx", "xlsx", "pptx", "odf", "epub", "zip") else "zip")
    if re.search(rb"\d+ \d+ obj", body) and b"endobj" in body: clues.append("pdf")
    if b"\xff\xdb\x00" in body and b"\xff\xda\x00" in body: clues.append("jpeg")
    if b"IDAT" in body or b"IHDR" in body: clues.append("png")
    if b"mdat" in body[:4096] or b"ftyp" in body[:4096] or b"moov" in body[:4096]: clues.append("mp4")
    if b"WAVE" in body[:256] or b"data" in body[:256] and hint == "wav": clues.append("wav")
    if b"SQLite format 3" in body[:4096]: clues.append("sqlite")
    if hint in clues:
        return hint, "damaged start"
    if clues and zero_start:
        return clues[0], "damaged start"
    if looks_text(h[:65536]):
        return "text", ""
    if hint in ("jpeg", "wav", "mp4", "sqlite", "pdf", "png", "mp3") and zero_start:
        return hint, "damaged start"
    if hint == "mp3" and _mp3_chain(h, anywhere=True):
        return "mp3", "damaged start"
    if hint == "sqlite" and re.search(rb"CREATE (TABLE|INDEX) ", h):
        return "sqlite", "damaged start"       # (many other programs call their own files .db)
    return "unknown", ""


def _mp3_chain(h, anywhere=False):
    """Three MPEG audio frames in a row (so a random 0xFF byte doesn't count)."""
    try:
        import bf_audio
    except ImportError:
        return False
    return bf_audio.find_chain(h, 0, len(h) if anywhere else 4096) is not None


# ---------------------------------------------------------------- where results go

UNDO_LOG = os.path.join(STICK, "Reports", "brokenfiles-undo.jsonl")
NAME_MAX = 255            # bytes in one file name on every file system the stick meets


def fit_name(stem, suffix, limit=NAME_MAX):
    """stem + suffix, with the stem shortened so the whole name fits the file system's limit."""
    while stem and len(os.fsencode(stem + suffix)) > limit:
        stem = stem[:-1]
    return stem.rstrip() + suffix if len(os.fsencode(stem + suffix)) <= limit else suffix[-limit:]


def _log_rows(rows):
    """Append rows to the undo log. JSON with escapes, so any file name (tabs, line breaks, bytes that aren't
    UTF-8) is stored safely. Raises Plain when the stick can't hold the log: then nothing may be written."""
    try:
        os.makedirs(os.path.dirname(UNDO_LOG), exist_ok=True)
        with open(UNDO_LOG, "a", encoding="ascii") as f:
            if f.tell() > 0:
                with open(UNDO_LOG, "rb") as g:
                    g.seek(-1, 2)
                    if g.read(1) != b"\n":
                        f.write("\n")          # a line cut short by a power cut must not swallow this one
            for r in rows:
                f.write(json.dumps(r) + "\n")
            f.flush()
            os.fsync(f.fileno())
    except (OSError, ValueError) as e:
        raise Plain("the undo list on the stick (Reports/brokenfiles-undo.jsonl) could not be written (%s), so "
                    "nothing was written: every repaired copy must be listed there first so it can be taken away "
                    "again" % ("the stick is full" if getattr(e, "errno", None) == 28 else
                               "the stick is read-only or full"))


def _read_log():
    try:
        with open(UNDO_LOG, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError:
        return None
    rows = []
    for l in lines:
        try:
            r = json.loads(l)
        except ValueError:
            continue          # a half-written line (power cut): skip it, keep the rest
        if isinstance(r, dict) and isinstance(r.get("created"), str):
            rows.append(r)
    return rows


class Run(object):
    def __init__(self, out_dir=None, as_json=False, ref=None):
        self.out_dir = out_dir; self.as_json = as_json; self.ref = ref
        self.id = time.strftime("%Y%m%d-%H%M%S")
        self.created = []
        self.planned = []
        self.on_stick = 0
        self._earlier = None
        self.brief = False; self.shown = {}      # a folder check lists the first few of each kind, then counts
        self.counts = {"checked": 0, "fine": 0, "repaired": 0, "partial": 0, "failed": 0, "hopeless": 0,
                       "skipped": 0, "damaged": 0}

    def name_for(self, original, kind):
        folder = self.out_dir or os.path.dirname(os.path.abspath(original))
        stem, ext = os.path.splitext(os.path.basename(original))
        if not ext or len(ext) > 6:
            stem, ext = os.path.basename(original), ""
        if not self.out_dir and not os.access(folder, os.W_OK):
            folder = os.path.join(STICK, "Recovered", "Repaired")
            self.on_stick += 1
        made = []
        run = self

        def name(new_ext=None):
            e = new_ext if new_ext is not None else (ext or DEFAULT_EXT.get(kind, ""))
            if new_ext and ext and new_ext.lower() == ext.lower():
                e = ext
            os.makedirs(folder, exist_ok=True)
            n = 1
            while True:
                tag = " (repaired)" if n == 1 else " (repaired %d)" % n
                p = os.path.join(folder, fit_name(stem, tag + e, NAME_MAX - 6))   # room for ".part"/".qpdf"
                if not os.path.exists(p) and not os.path.exists(p + ".part") and p not in made:
                    # write-ahead: the name goes into the undo log BEFORE anything is written, so even a
                    # power cut or a killed run leaves nothing that the undo can't find
                    _log_rows([{"run": run.id, "created": os.path.abspath(p), "from": os.path.abspath(original),
                                "planned": True}])
                    made.append(p); run.planned.append(p)
                    return p
                n += 1
        return name

    def log_created(self, original, outputs):
        """The undo log: every file this tool creates, so one command can take them all away again."""
        for p in outputs:
            self.created.append(p)
        if not outputs:
            return
        try:
            _log_rows([{"run": self.id, "created": os.path.abspath(p), "from": os.path.abspath(original)}
                       for p in outputs])
        except Plain:
            pass              # the planned rows written before already cover these files

    def earlier_copy(self, original):
        """A repaired copy made from this original by an earlier run that is still there and newer than the
        original (so running twice doesn't make a second copy). None if there is none."""
        if self._earlier is None:
            self._earlier = {}
            for r in _read_log() or []:
                if not r.get("planned") and isinstance(r.get("from"), str):
                    self._earlier.setdefault(r["from"], []).append(r["created"])
        try:
            mt = os.path.getmtime(original)
        except OSError:
            return None
        for p in self._earlier.get(os.path.abspath(original), []):
            try:
                if p not in self.created and os.path.exists(p) and os.path.getmtime(p) >= mt - 2:
                    return p
            except OSError:
                pass
        return None


def say(msg=""):
    try:
        print(msg, flush=True)
    except UnicodeEncodeError:
        print(msg.encode("ascii", "replace").decode("ascii"), flush=True)


def short(path):
    """Paths in messages with the home folder shown as ~ (keeps user names out of reports). Line breaks, tabs
    and other control characters in a name are shown as \\n, \\t ... so every message stays on one line."""
    home = os.path.expanduser("~")
    p = os.path.abspath(path)
    if home and home != "/" and p.startswith(home + os.sep):
        p = "~" + p[len(home):]
    else:
        p = re.sub(r"^(/Users/|/home/|[A-Za-z]:\\Users\\)[^/\\]+", r"\1~", p)
    p = re.sub(r"[\x00-\x1f\x7f]", lambda m: {"\n": "\\n", "\t": "\\t", "\r": "\\r"}.get(m.group(), "\\x%02x" % ord(m.group())), p)
    # bytes that aren't valid UTF-8 (possible on Linux) are shown as "?" instead of breaking the output
    return p.encode("utf-8", "replace").decode("utf-8") if re.search("[\udc80-\udcff]", p) else p


# ---------------------------------------------------------------- one file

HANDLERS = {  # kind -> (module, check function, repair function)
    "docx": ("bf_zip", "check", "repair"), "xlsx": ("bf_zip", "check", "repair"), "pptx": ("bf_zip", "check", "repair"),
    "odf": ("bf_zip", "check", "repair"), "epub": ("bf_zip", "check", "repair"), "zip": ("bf_zip", "check", "repair"),
    "pdf": ("bf_pdf", "check", "repair"), "jpeg": ("bf_image", "check_jpeg", "repair_jpeg"),
    "png": ("bf_image", "check_png", "repair_png"), "mp4": ("bf_video", "check", "repair"),
    "mp3": ("bf_audio", "check_mp3", "repair_mp3"), "wav": ("bf_audio", "check_wav", "repair_wav"),
    "7z": ("bf_archive", "check", "repair"), "rar": ("bf_archive", "check", "repair"),
    "sqlite": ("bf_sqlite", "check", "repair"), "text": ("bf_text", "check", "repair"),
}


def checker(kind):
    m, c, _ = HANDLERS[kind]
    return getattr(__import__(m), c)


def repairer(kind):
    m, _, r = HANDLERS[kind]
    return getattr(__import__(m), r)


class _TimeUp(NeedsTool):
    pass


class _Limit(object):
    """Mac and Linux: stop working on a file that takes far longer than its size explains (a trap or odd damage)."""
    def __init__(self, seconds):
        self.s = seconds; self.on = False

    def __enter__(self):
        try:
            import signal
            def up(signum, frame):
                raise _TimeUp("it took too long, so it was left alone")
            self.old = signal.signal(signal.SIGALRM, up); signal.setitimer(signal.ITIMER_REAL, self.s, 20); self.on = True
        except (ImportError, AttributeError, ValueError):
            pass

    def __exit__(self, *a):
        if self.on:
            import signal
            signal.setitimer(signal.ITIMER_REAL, 0); signal.signal(signal.SIGALRM, self.old)


SCAN_SKIP_KINDS = ("text", "sqlite")      # the automatic scan leaves these to a person: odd encodings are often on purpose
SCAN_MAX_BYTES = 2 << 30                   # and doesn't read through huge files (videos are checked by structure only)


def fix_one(run, path, check_only=False, force=False, quiet_fine=False, auto=False):
    """Returns the Outcome (also printed)."""
    run.counts["checked"] += 1
    name = short(path)
    try:
        if cloud_only(path):
            run.counts["skipped"] += 1
            o = Outcome("skipped", "Not checked: it is only in the cloud (checking it would download it).")
            if not quiet_fine:
                report(run, path, "unknown", o)
            return o
        size = os.path.getsize(path)
        if auto and size > SCAN_MAX_BYTES:
            with open(path, "rb") as f:
                if not f.read(1 << 20).strip(b"\x00\xff"):      # a big, mostly empty disk image: hours to read through
                    run.counts["skipped"] += 1
                    return Outcome("skipped", "")
        kind, note = detect(path)
        if auto and (kind in SCAN_SKIP_KINDS or (kind != "mp4" and os.path.getsize(path) > SCAN_MAX_BYTES)):
            run.counts["skipped"] += 1
            return Outcome("skipped", "")
    except Exception as e:
        debug_trace()
        o = Outcome("failed", "Could not read it: " + plain_error(e) + ".")
        report(run, path, "unknown", o)
        return o
    if kind == "empty" and auto and EXT_HINT.get(os.path.splitext(path)[1].lower(), "text") == "text":
        run.counts["skipped"] += 1          # programs leave empty marker files everywhere on purpose
        return Outcome("skipped", "")
    if kind in ("empty", "zeros"):
        what = "is 0 bytes long" if kind == "empty" else "contains only zeros"
        o = Outcome("hopeless", "This file %s: the name survived but the contents are gone, so there is nothing "
                                "left to repair. %s" % (what, DEEP))
        report(run, path, kind, o)
        return o
    if kind == "unknown":
        run.counts["skipped"] += 1
        o = Outcome("skipped", "Not a type of file this tool can check.")
        if not quiet_fine:
            report(run, path, kind, o)
        return o
    try:
        try:
            with _Limit(120 + size / 5e6):
                problems = [] if note else (checker(kind)(path) or [])
        except NeedsTool as e:
            run.counts["skipped"] += 1
            o = Outcome("skipped", "Not checked: %s." % e)
            if not quiet_fine:
                report(run, path, kind, o)
            return o
        if note:
            problems = ["the start of the file is damaged" if note == "damaged start" else note]
        if not problems and not force:
            o = Outcome("fine", "Looks fine: nothing to repair.")
            if not quiet_fine:
                report(run, path, kind, o)
            else:
                run.counts["fine"] += 1
            return o
        if check_only:
            o = Outcome("damaged", "Damaged: " + "; ".join(problems) + ".")
            report(run, path, kind, o)
            return o
        earlier = None if force else run.earlier_copy(path)
        if earlier:
            # running twice must not pile up copies (on a read-only disk they would fill the stick)
            run.counts["skipped"] += 1
            o = Outcome("skipped", "Already repaired by an earlier run: %s (run with --force to repair it again)."
                        % short(earlier))
            if not quiet_fine:
                report(run, path, kind, o)
            return o
        if not quiet_fine:
            say("Repairing %s (%s): %s..." % (name, KIND_NAMES.get(kind, kind), "; ".join(problems) or "checking"))
        fn = repairer(kind)
        before = len(run.planned)
        try:
            with _Limit(7200 if kind == "mp4" else 1200 + size / 1e6):
                o = fn(path, run.name_for(path, kind), **_extra(kind, run, note))
            _prove(kind, o)
        finally:
            _tidy_own(run.planned[before:])
    except Exception as e:
        debug_trace()
        o = Outcome("failed", "Could not repair it: " + plain_error(e) + ". The original was not changed.")
    run.log_created(path, [p for p in o.outputs if os.path.exists(p)])
    report(run, path, kind, o)
    return o


def _prove(kind, o):
    """"Repaired" is only said when the new file passes the same check the damaged one failed."""
    if o.status != "repaired" or not o.outputs or not os.path.isfile(o.outputs[0]):
        return
    try:
        with _Limit(600):
            left = checker(kind)(o.outputs[0])
    except NeedsTool:
        return
    except Exception:
        left = ["it could not be read back"]
    if left:
        o.status = "partial"
        o.message += " The new copy still isn't perfect, so check that it opens."
        o.notes.append("checking the new copy: " + "; ".join(left))


def _tidy_own(paths):
    """After a repair (finished, failed or interrupted): an EMPTY folder this run made for its results is
    taken away again (it holds nothing, so nothing is lost), so a failed archive doesn't leave a "(repaired)"
    folder behind that would stop the next scan from trying again."""
    for p in paths:
        try:
            if os.path.isdir(p) and not os.listdir(p):
                os.rmdir(p)
        except OSError:
            pass


def _extra(kind, run, note):
    if kind in ("mp4", "jpeg", "wav"):
        return {"ref": run.ref, "note": note}
    if kind in ("docx", "xlsx", "pptx", "odf", "epub", "zip"):
        return {"kind_hint": kind}
    if kind in ("png", "pdf", "sqlite", "mp3"):
        return {"note": note}
    return {}


def report(run, path, kind, o):
    st = o.status
    o.message = re.sub(r"[\x00-\x1f\x7f]", "?", o.message)      # names from inside a file can hold line breaks
    if st in run.counts:
        run.counts[st] += 1
    if run.as_json:
        d = o.as_dict(); d.update({"file": short(path), "type": kind,
                                   "outputs": [short(p) for p in o.outputs]})
        say(json.dumps(d))
        return
    label = {"repaired": "REPAIRED", "partial": "PARTLY REPAIRED", "failed": "NOT REPAIRED", "hopeless": "CAN'T BE REPAIRED",
             "fine": "OK", "skipped": "SKIPPED", "damaged": "DAMAGED"}.get(st, st.upper())
    if run.brief and st in ("damaged", "failed", "hopeless"):
        run.shown[st] = run.shown.get(st, 0) + 1
        if run.shown[st] > 10:
            return
    say("%s: %s" % (label, short(path)))
    say("  " + o.message)
    for n in o.notes:
        say("  - " + n)
    for p in o.outputs:
        say("  saved as: " + short(p))
    # one machine-readable line per file for the app (no personal data beyond the file's own path)
    if st not in ("fine", "skipped"):
        say("BROKENFILES: %s %s %s %s" % (st, kind, pct(o.saved) if o.saved is not None else "-", short(path)))


# ---------------------------------------------------------------- folders and the automatic scan

SKIP_DIRS = {".git", "node_modules", "Library", "AppData", ".Trash", "$RECYCLE.BIN", "System Volume Information",
             ".cache", "__pycache__", "Quarantine", ".svn", "Applications", "Program Files", "Windows"}


def walk(folder, deadline=None, limit=None):
    n = 0
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".") and not REPAIRED.search(d)]
        for f in sorted(files):
            if deadline and time.time() > deadline:
                return
            if f.startswith(".") or REPAIRED.search(os.path.splitext(f)[0]) or f.endswith(".part"):
                continue
            p = os.path.join(root, f)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            stem = os.path.splitext(p)[0]
            # already repaired before: don't do it again
            if any(os.path.exists(stem + " (repaired)" + e) for e in ("", os.path.splitext(p)[1], ".txt")):
                continue
            yield p
            n += 1
            if limit and n >= limit:
                return


def default_places():
    home = os.path.expanduser("~")
    homes = [home]
    # run as root/administrator from the stick: look in every user's folders
    for base in ("/Users", "/home", os.path.join(os.environ.get("SystemDrive", "C:") + "\\", "Users")):
        if os.path.isdir(base):
            try:
                for d in os.listdir(base):
                    p = os.path.join(base, d)
                    if d not in ("Shared", "Public", "Default", "Default User", "All Users") and os.path.isdir(p) \
                            and p not in homes:
                        homes.append(p)
            except OSError:
                pass
    out = []
    for h in homes:
        for sub in ("Desktop", "Documents", "Pictures", "Movies", "Videos", "Music", "Downloads", "DCIM"):
            p = os.path.join(h, sub)
            if os.path.isdir(p) and p not in out:
                out.append(p)
    return out


def _cache_key(p):
    """Files the scan already looked at, remembered without their names: a fingerprint of path, size and time."""
    import hashlib
    try:
        st = os.stat(p)
    except OSError:
        return None
    return hashlib.sha256(("%s|%d|%d" % (os.path.abspath(p), st.st_size, int(st.st_mtime))).encode("utf-8", "replace")).hexdigest()[:24]


def scan(run, places, seconds, check_only=False):
    deadline = time.time() + seconds; run.brief = not run.as_json
    say("Looking for damaged files in %d place%s (up to %d s)..." % (len(places), "" if len(places) == 1 else "s", seconds))
    cache_path = os.path.join(STICK, "Reports", "brokenfiles-seen.json")
    try:
        with open(cache_path, encoding="utf-8") as f:
            seen = json.load(f)
        if not isinstance(seen, dict):
            seen = {}
    except (OSError, ValueError):
        seen = {}
    for place in places:
        for p in walk(place, deadline):
            k = _cache_key(p)
            if k and k in seen:
                run.counts["checked"] += 1
                c = seen[k]
                if c in run.counts: run.counts[c] += 1
                continue
            o = fix_one(run, p, check_only=check_only, quiet_fine=True, auto=True)
            if k and o.status in ("fine", "skipped", "failed", "hopeless") and not check_only:
                seen[k] = o.status
    try:
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        if len(seen) > 500000:
            seen = dict(list(seen.items())[-250000:])
        with open(cache_path + ".part", "w", encoding="utf-8") as f:
            json.dump(seen, f)
        os.replace(cache_path + ".part", cache_path)
    except OSError:
        pass
    if time.time() > deadline:
        say("Stopped looking after %d seconds; run it on a single folder to check everything there." % seconds)


# ---------------------------------------------------------------- undo / restore

def _move_into(q, n, p):
    """Move one of our files into quarantine folder q and record it there. Returns the new place."""
    import shutil
    os.makedirs(q, exist_ok=True)
    dest = os.path.join(q, fit_name("", "%03d %s" % (n, os.path.basename(p))))
    # record first (JSON: any file name is stored safely), then move; a record whose file never arrived is
    # simply skipped by --restore
    with open(os.path.join(q, "restore-log.jsonl"), "a", encoding="ascii") as f:
        f.write(json.dumps({"moved_to": os.path.basename(dest), "from": p}) + "\n")
        f.flush(); os.fsync(f.fileno())
    shutil.move(p, dest)
    return dest


def undo(which):
    rows = _read_log()
    if rows is None:
        say("Nothing to undo: no repaired copies have been made from this stick.")
        return 0
    if not rows:
        say("Nothing to undo."); return 0
    runs = sorted(set(str(r.get("run")) for r in rows))
    pick = rows if which == "all" else [r for r in rows if str(r.get("run")) == runs[-1]]
    q = os.path.join(STICK, "Quarantine", "brokenfiles-undo-" + time.strftime("%Y%m%d-%H%M%S"))
    n = 0
    while os.path.exists(q if n == 0 else "%s-%d" % (q, n)):
        n += 1
    q = q if n == 0 else "%s-%d" % (q, n)
    moved = 0; missing = 0; failed = []
    # one entry per file; "planned" rows were written before the file was made (it may never have been)
    paths = []; confirmed = set()
    for r in pick:
        if r["created"] not in paths:
            paths.append(r["created"])
        if not r.get("planned"):
            confirmed.add(r["created"])
    for p in paths:
        # the file itself, and what an interrupted run may have left half-written next to it
        found = [x for x in (p, p + ".part", p + ".qpdf") if os.path.lexists(x)]
        if not found and p in confirmed:
            missing += 1
        for x in found:
            try:
                _move_into(q, moved + 1, x)
                moved += 1
            except (OSError, ValueError) as e:
                failed.append(x)
                say("Could not move %s: %s." % (short(x), plain_error(e)))
    keep = [r for r in rows if r not in pick or r["created"] in failed]
    try:
        with open(UNDO_LOG + ".new", "w", encoding="ascii") as f:
            for r in keep:
                f.write(json.dumps(r) + "\n")
        os.replace(UNDO_LOG + ".new", UNDO_LOG)
    except OSError:
        say("Note: the undo list could not be updated (is the stick full?); running --undo again is harmless.")
    if moved:
        say("Undone: moved %d repaired cop%s to %s (nothing was deleted; the originals were never changed)."
            % (moved, "y" if moved == 1 else "ies", short(q)))
        say("To put them back: python3 \"%s\" --restore \"%s\"" % (os.path.join(HERE, "fixfile.py"), q))
    if missing:
        say("%d repaired cop%s had already been moved or removed by someone." % (missing, "y" if missing == 1 else "ies"))
    if not moved and not missing and not failed:
        say("Nothing to undo.")
    return 1 if failed else 0


def _restore_rows(folder):
    """[(name in the quarantine folder, original place)] from restore-log.jsonl (or the older .tsv)."""
    rows = []
    try:
        with open(os.path.join(folder, "restore-log.jsonl"), encoding="utf-8", errors="replace") as f:
            for l in f:
                try:
                    r = json.loads(l)
                    rows.append((r["moved_to"], r["from"]))
                except (ValueError, KeyError, TypeError):
                    continue
    except OSError:
        pass
    try:
        with open(os.path.join(folder, "restore-log.tsv"), encoding="utf-8") as f:
            rows += [tuple(l.rstrip("\n").split("\t", 1)) for l in f if "\t" in l]
    except OSError:
        pass
    return rows


def restore(folder):
    import shutil
    rows = _restore_rows(folder)
    if not rows:
        say("That folder has no restore log (restore-log.jsonl), so I don't know where its files came from.")
        return 1
    run = Run()
    n = 0; left = 0
    for name, dest in rows:
        src = os.path.join(folder, name)
        if not os.path.lexists(src):
            continue
        if os.path.lexists(dest):
            left += 1
            say("Not put back (a file with that name is already there): %s" % short(dest)); continue
        try:
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            # back in the undo list first, so the restored copy can be taken away again with --undo
            _log_rows([{"run": run.id, "created": dest, "from": "", "restored": True}])
            shutil.move(src, dest); n += 1
        except (OSError, Plain) as e:
            left += 1
            say("Could not put back %s: %s." % (short(dest), plain_error(e)))
    say("Put back %d file%s." % (n, "" if n == 1 else "s"))
    if left:
        say("%d file%s stayed in %s." % (left, "" if left == 1 else "s", short(folder)))
    return 1 if left else 0


# ---------------------------------------------------------------- command line

def summary(run):
    c = run.counts
    for st, label in (("damaged", "damaged"), ("failed", "not repaired"), ("hopeless", "empty")):
        if run.shown.get(st, 0) > 10:
            say("... and %d more %s (check a smaller folder to see them all)" % (run.shown[st] - 10, label))
    say("")
    parts = ["checked %d" % c["checked"]]
    for k, label in (("damaged", "damaged (nothing changed: check only)"), ("repaired", "repaired completely"),
                     ("partial", "partly repaired"), ("failed", "could not be repaired"),
                     ("hopeless", "empty (nothing left to repair)"), ("fine", "fine")):
        if c[k]:
            parts.append("%d %s" % (c[k], label))
    say("Summary: " + ", ".join(parts) + ".")
    if c["repaired"] or c["partial"]:
        if run.on_stick:
            say("Repaired copies sit next to the originals as \"... (repaired)\"; where the original's folder was "
                "read-only they are on the stick in %s. The originals were not changed." % short(os.path.join(STICK, "Recovered", "Repaired")))
        else:
            say("Repaired copies sit next to the originals as \"... (repaired)\". The originals were not changed.")
        say("To take the repaired copies away again: python3 \"%s\" --undo" % os.path.join(HERE, "fixfile.py"))
    say(_marker(c))


def _marker(c):
    return "BROKENFILES-SUMMARY checked=%d damaged=%d repaired=%d partial=%d failed=%d empty=%d fine=%d" % (
        c["checked"], c["damaged"], c["repaired"], c["partial"], c["failed"], c["hopeless"], c["fine"])


def main(argv):
    args = list(argv)
    opts = {"check": False, "json": False, "ref": None, "out": None, "scan": False, "seconds": 300, "force": False}
    targets = []
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("-h", "--help"):
            say(__doc__.strip()); return 0
        if a == "--version":
            say("fixfile " + VERSION); return 0
        if a == "--undo":
            which = args[i + 1] if i + 1 < len(args) and args[i + 1] in ("last", "all") else "last"
            return undo(which)
        if a == "--restore":
            if i + 1 >= len(args):
                say("Say which quarantine folder to restore from."); return 2
            return restore(args[i + 1])
        if a in ("--ref", "--out", "--limit-seconds"):
            if i + 1 >= len(args):
                say("%s needs a value after it." % a); return 2
            v = args[i + 1]
            if a == "--ref": opts["ref"] = v
            elif a == "--out": opts["out"] = v
            else:
                try: opts["seconds"] = max(5, int(v))
                except ValueError:
                    say("--limit-seconds needs a number of seconds."); return 2
            i += 2; continue
        if a == "--check": opts["check"] = True
        elif a == "--json": opts["json"] = True
        elif a == "--scan": opts["scan"] = True
        elif a == "--force": opts["force"] = True
        elif a.startswith("--"):
            say("Unknown option %s (try --help)." % a); return 2
        else:
            targets.append(a)
        i += 1
    if opts["ref"] and not os.path.isfile(opts["ref"]):
        say("The reference file given with --ref doesn't exist."); return 2
    if opts["out"]:
        try:
            os.makedirs(opts["out"], exist_ok=True)
        except OSError as e:
            say("Can't use that output folder: %s." % plain_error(e)); return 2
    run = Run(opts["out"], opts["json"], opts["ref"])
    if opts["scan"]:
        places = targets or default_places()
        if not places:
            say("No document, picture or video folders found to look in."); return 0
        scan(run, places, opts["seconds"], opts["check"])
        summary(run)
        return 0
    if not targets:
        say(__doc__.strip()); return 2
    for t in targets:
        if os.path.isdir(t):
            home = os.path.realpath(t) == os.path.realpath(os.path.expanduser("~"))   # everything: like the automatic scan
            run.brief = not run.as_json
            files = list(walk(t))
            say("Checking %d file%s in %s..." % (len(files), "" if len(files) == 1 else "s", short(t)))
            for p in files:
                fix_one(run, p, opts["check"], opts["force"], quiet_fine=run.brief, auto=home)
        elif os.path.isfile(t):
            fix_one(run, t, opts["check"], opts["force"])
        elif os.path.exists(t):
            say("%s is not a normal file (a device or special file); nothing done." % short(t))
        else:
            say("Can't find %s." % short(t))
    if len(targets) > 1 or any(os.path.isdir(t) for t in targets):
        summary(run)
    else:
        say(_marker(run.counts))
    return 1 if run.counts["failed"] else 0


def _stop_on_signal(signum, frame):
    raise KeyboardInterrupt


if __name__ == "__main__":
    import signal
    # a closed window or a "stop" from the app ends the run like Ctrl+C: half-written results are cleaned up
    for _s in ("SIGTERM", "SIGHUP", "SIGBREAK"):
        if hasattr(signal, _s):
            try:
                signal.signal(getattr(signal, _s), _stop_on_signal)
            except (ValueError, OSError):
                pass
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        say("Stopped. Anything finished so far was kept; originals were never changed.")
        sys.exit(130)
    except SystemExit:
        raise
    except BaseException as e:
        debug_trace()
        say("fixfile stopped: " + plain_error(e) + ". No original file was changed.")
        sys.exit(1)
