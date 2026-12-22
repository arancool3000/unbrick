#!/usr/bin/env python3
"""Unbrick "Files that won't open": works out what a file really is, gives it the right name, says which free
app opens it, converts awkward formats, and hands damaged files to the broken-file repairer. Mac, Linux, Windows.

Each file goes through these steps:
  1 identify  read the first bytes of the file (its "magic number"): the contents say what it is, not the name
  2 name      compare that with the file's extension; a wrong or missing extension is the most common reason
              a file "won't open" (MODE=auto saves a copy with the right extension next to it)
  3 app       name a free app that opens this kind of file on Windows, Mac and Linux
  4 convert   old or awkward formats (HEIC photos, .doc, .wma, .wps...) get a modern copy, made by a tool already
              on this computer (sips, textutil, afconvert, LibreOffice, ffmpeg, PowerShell)
  5 damage    an empty, zero-filled or broken file goes to the broken-file repairer (fixers/brokenfiles/fixfile.py)
MODE=scan explains only and writes nothing. MODE=auto also makes the copies. Originals are never changed;
every new file is listed in Reports/fileopen-undo.jsonl and "fileopen.py undo" moves them to Quarantine/.

    python3 fileopen.py <file or folder> [...]     (no path: the Downloads folder)
    python3 fileopen.py undo
"""
import os, sys, re, stat, json, time, shutil, struct, zipfile, platform, subprocess, traceback

OS = platform.system(); MODE = (os.environ.get("MODE") or "scan").lower()
HERE = os.path.dirname(os.path.abspath(__file__))
STICK = os.environ.get("UNBRICK_STICK") or os.path.dirname(HERE)
REPORTS = os.path.join(STICK, "Reports"); UNDO = os.path.join(REPORTS, "fileopen-undo.jsonl"); LOG = os.path.join(REPORTS, "fileopen.log")
FIXFILE = os.path.join(HERE, "fixers", "brokenfiles", "fixfile.py")
MAX_FILES = 5000

HOLD = None      # a list while a folder's files are checked: what is said about files with nothing wrong isn't all printed
def say(s=""):
    if HOLD is not None: HOLD.append(s)
    else: print(s, flush=True)
def log(s):
    try:
        os.makedirs(REPORTS, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f: f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + s + "\n")
    except OSError: pass
def run(cmd, t=300):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace")
        if r.returncode: log("command failed %r: %s" % (cmd, (r.stderr or r.stdout)[-500:]))
        return r.returncode == 0
    except Exception as e:
        log("command error %r: %s" % (cmd, e)); return False
def which(*names):
    for n in names:
        p = shutil.which(n)
        if p: return p
    for p in ("/Applications/LibreOffice.app/Contents/MacOS/soffice", r"C:\Program Files\LibreOffice\program\soffice.exe",
              r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"):
        if "soffice" in names and os.path.isfile(p): return p
    return None

# ---- step 1: what is it? ------------------------------------------------------------------------------------
# kind -> (plain name, usual extensions (first = preferred), category)
K = {
 "jpg": ("JPEG photo", ["jpg", "jpeg", "jpe", "jfif"], "image"), "png": ("PNG picture", ["png"], "image"),
 "gif": ("GIF picture", ["gif"], "image"), "bmp": ("BMP picture", ["bmp", "dib"], "image"),
 "tif": ("TIFF picture", ["tif", "tiff"], "image"), "webp": ("WebP picture", ["webp"], "image"),
 "heic": ("HEIC photo (iPhone)", ["heic", "heif"], "image"), "avif": ("AVIF picture", ["avif"], "image"),
 "ico": ("icon", ["ico"], "image"), "psd": ("Photoshop picture", ["psd"], "image"), "jxl": ("JPEG XL picture", ["jxl"], "image"),
 "cr2": ("Canon RAW photo", ["cr2"], "image"), "cr3": ("Canon RAW photo", ["cr3"], "image"), "nef": ("Nikon RAW photo", ["nef"], "image"),
 "arw": ("Sony RAW photo", ["arw"], "image"), "dng": ("DNG RAW photo", ["dng"], "image"), "orf": ("Olympus RAW photo", ["orf"], "image"),
 "rw2": ("Panasonic RAW photo", ["rw2"], "image"), "raf": ("Fujifilm RAW photo", ["raf"], "image"), "svg": ("SVG drawing", ["svg"], "image"),
 "xcf": ("GIMP picture", ["xcf"], "image"), "exr": ("OpenEXR picture", ["exr"], "image"),
 "mp4": ("MP4 video", ["mp4", "m4v"], "video"), "mov": ("QuickTime video", ["mov"], "video"), "3gp": ("phone video (3GP)", ["3gp", "3g2"], "video"),
 "avi": ("AVI video", ["avi"], "video"), "mkv": ("Matroska video", ["mkv"], "video"), "webm": ("WebM video", ["webm"], "video"),
 "flv": ("Flash video", ["flv"], "video"), "wmv": ("Windows Media video/audio", ["wmv", "wma", "asf"], "video"),
 "mpg": ("MPEG video", ["mpg", "mpeg", "vob"], "video"), "ts": ("MPEG-TS video (camcorder/TV)", ["ts", "mts", "m2ts"], "video"),
 "mp3": ("MP3 audio", ["mp3"], "audio"), "wav": ("WAV audio", ["wav"], "audio"), "flac": ("FLAC audio", ["flac"], "audio"),
 "ogg": ("Ogg audio", ["ogg", "oga", "opus"], "audio"), "m4a": ("AAC audio (M4A)", ["m4a", "m4b", "aac"], "audio"),
 "aiff": ("AIFF audio", ["aiff", "aif"], "audio"), "amr": ("phone voice memo (AMR)", ["amr"], "audio"), "mid": ("MIDI music", ["mid", "midi"], "audio"),
 "caf": ("Apple CAF audio", ["caf"], "audio"),
 "pdf": ("PDF document", ["pdf"], "document"), "rtf": ("RTF document", ["rtf"], "document"),
 "doc": ("old Word document (.doc)", ["doc"], "document"), "xls": ("old Excel spreadsheet (.xls)", ["xls"], "document"),
 "ppt": ("old PowerPoint (.ppt)", ["ppt"], "document"), "msg": ("Outlook email (.msg)", ["msg"], "document"),
 "msi": ("Windows installer (.msi)", ["msi"], "program"), "ole": ("old Microsoft Office file", ["doc"], "document"),
 "docx": ("Word document", ["docx"], "document"), "xlsx": ("Excel spreadsheet", ["xlsx"], "document"),
 "pptx": ("PowerPoint presentation", ["pptx"], "document"), "odt": ("OpenDocument text", ["odt"], "document"),
 "ods": ("OpenDocument spreadsheet", ["ods"], "document"), "odp": ("OpenDocument presentation", ["odp"], "document"),
 "odg": ("OpenDocument drawing", ["odg"], "document"), "pages": ("Apple Pages document", ["pages"], "document"),
 "numbers": ("Apple Numbers spreadsheet", ["numbers"], "document"), "key": ("Apple Keynote presentation", ["key"], "document"),
 "wps": ("old Microsoft Works document", ["wps"], "document"), "html": ("web page", ["html", "htm"], "document"),
 "xml": ("XML data", ["xml"], "document"), "json": ("JSON data", ["json"], "document"), "eml": ("email (.eml)", ["eml"], "document"),
 "sqlite": ("SQLite database", ["sqlite", "db"], "document"), "mdb": ("Access database", ["mdb", "accdb"], "document"),
 "epub": ("e-book (EPUB)", ["epub"], "ebook"), "mobi": ("Kindle e-book (MOBI/AZW)", ["mobi", "azw", "azw3"], "ebook"),
 "djvu": ("DjVu scanned book", ["djvu"], "ebook"), "chm": ("Windows help file (.chm)", ["chm"], "ebook"),
 "zip": ("ZIP archive", ["zip"], "archive"), "rar": ("RAR archive", ["rar"], "archive"), "7z": ("7-Zip archive", ["7z"], "archive"),
 "gz": ("gzip archive", ["gz", "tgz"], "archive"), "bz2": ("bzip2 archive", ["bz2"], "archive"), "xz": ("xz archive", ["xz"], "archive"),
 "zst": ("Zstandard archive", ["zst"], "archive"), "tar": ("tar archive", ["tar"], "archive"), "cab": ("Windows cabinet (.cab)", ["cab"], "archive"),
 "dwg": ("AutoCAD drawing (DWG)", ["dwg"], "cad"), "dxf": ("CAD drawing (DXF)", ["dxf"], "cad"), "step": ("CAD model (STEP)", ["step", "stp"], "cad"),
 "stl": ("3D print model (STL)", ["stl"], "3d"), "3mf": ("3D print project (3MF)", ["3mf"], "3d"), "obj": ("3D model (OBJ)", ["obj"], "3d"),
 "gcode": ("3D printer job (G-code)", ["gcode"], "3d"), "glb": ("3D model (glTF binary)", ["glb"], "3d"), "blend": ("Blender scene", ["blend"], "3d"),
 "ttf": ("TrueType font", ["ttf"], "font"), "otf": ("OpenType font", ["otf"], "font"), "woff": ("web font (WOFF)", ["woff"], "font"),
 "woff2": ("web font (WOFF2)", ["woff2"], "font"), "ttc": ("font collection", ["ttc"], "font"),
 "exe": ("Windows program (.exe/.dll)", ["exe", "dll"], "program"), "elf": ("Linux program", [""], "program"),
 "macho": ("Mac program", [""], "program"), "jar": ("Java program (.jar)", ["jar"], "program"), "apk": ("Android app (.apk)", ["apk"], "program"),
 "deb": ("Debian/Ubuntu package (.deb)", ["deb"], "program"), "rpm": ("Linux package (.rpm)", ["rpm"], "program"),
 "iso": ("disc image (ISO)", ["iso"], "disk"), "dmg": ("Mac disk image (DMG)", ["dmg"], "disk"), "vhdx": ("virtual disk (VHDX)", ["vhdx"], "disk"),
 "vhd": ("virtual disk (VHD)", ["vhd"], "disk"), "vmdk": ("virtual disk (VMDK)", ["vmdk"], "disk"), "qcow2": ("virtual disk (QCOW2)", ["qcow2"], "disk"),
 "wim": ("Windows image (WIM)", ["wim", "esd"], "disk"), "img": ("disk image (raw, with partitions)", ["img"], "disk"),
 "txt": ("plain text", ["txt", "csv", "md", "log", "ini", "cfg", "conf", "py", "sh", "js", "css", "srt", "vtt", "ics", "vcf", "tsv", "nfo"], "text"),
}

# free app per category / kind: (Windows, Mac, Linux)
APPS = {
 "image": ("Photos (built in), or IrfanView", "Preview (built in)", "the image viewer (built in), or GIMP"),
 "raw": ("darktable or RawTherapee (free)", "Preview / Photos (built in)", "darktable or RawTherapee"),
 "heic": ("Photos with the free HEIF Image Extensions from the Microsoft Store", "Preview (built in)", "GIMP or the image viewer with libheif"),
 "psd": ("GIMP or Krita (free)", "Preview (built in) or GIMP", "GIMP or Krita"), "xcf": ("GIMP", "GIMP", "GIMP"),
 "video": ("VLC (free, plays almost anything)", "QuickTime (built in), or VLC", "VLC"),
 "audio": ("VLC or the Media Player (built in)", "Music / QuickTime (built in), or VLC", "VLC"),
 "mid": ("VLC with a soundfont, or MuseScore", "GarageBand (built in)", "VLC with fluidsynth, or MuseScore"),
 "pdf": ("your web browser (Edge), or SumatraPDF", "Preview (built in)", "the document viewer (built in)"),
 "office": ("LibreOffice (free); Microsoft Office online is free in a browser", "LibreOffice, or Pages/Numbers/Keynote (free)", "LibreOffice"),
 "apple": ("iCloud.com in a browser (free), or ask for a PDF/Word copy", "Pages / Numbers / Keynote (free from the App Store)", "iCloud.com in a browser"),
 "web": ("your web browser", "your web browser", "your web browser"), "text": ("Notepad (built in)", "TextEdit (built in)", "the text editor (built in)"),
 "msg": ("Outlook, or the free MsgViewer", "the free MsgViewer, or Outlook", "the free MsgViewer"),
 "eml": ("Mail / Outlook / Thunderbird", "Mail (built in)", "Thunderbird"),
 "sqlite": ("DB Browser for SQLite (free)", "DB Browser for SQLite", "DB Browser for SQLite"),
 "mdb": ("Microsoft Access, or LibreOffice Base", "MDB Viewer, or LibreOffice Base", "LibreOffice Base (with mdbtools)"),
 "ebook": ("Calibre (free)", "Books (built in) for EPUB, or Calibre", "Calibre"), "djvu": ("SumatraPDF or WinDjView", "DjView", "the document viewer (Evince)"),
 "chm": ("double-click (Windows opens it itself)", "Calibre or iChm", "xchm"),
 "archive": ("7-Zip (free) or File Explorer for ZIP", "The Unarchiver (free) or Archive Utility (built in)", "the archive manager (built in)"),
 "cad": ("FreeCAD or LibreCAD (free); Autodesk DWG TrueView for DWG", "FreeCAD or LibreCAD", "FreeCAD or LibreCAD"),
 "3d": ("3D Viewer (built in), or PrusaSlicer / Bambu Studio / Cura", "PrusaSlicer, Bambu Studio or Cura (free)", "PrusaSlicer or Cura"),
 "gcode": ("send it to the 3D printer, or preview it in PrusaSlicer", "PrusaSlicer's G-code viewer", "PrusaSlicer's G-code viewer"),
 "blend": ("Blender (free)", "Blender", "Blender"),
 "font": ("double-click, then Install", "Font Book (built in)", "the font viewer (built in)"),
 "exe": ("it is a program: only run it if you trust where it came from", "it is a Windows program: it will not run on a Mac", "it is a Windows program: Wine can run some"),
 "elf": ("it is a Linux program", "it is a Linux program", "make it executable and run it in a terminal"),
 "macho": ("it is a Mac program", "it is a Mac program", "it is a Mac program"),
 "jar": ("Java (free, from java.com or Adoptium)", "Java (free, from Adoptium)", "Java (OpenJDK, from the package manager)"),
 "apk": ("an Android phone or tablet", "an Android phone or tablet", "an Android phone or tablet"),
 "package": ("a Linux computer", "a Linux computer", "the package manager (double-click or apt/dnf)"),
 "msi": ("double-click to install", "it is a Windows installer", "it is a Windows installer"),
 "disk": ("double-click to mount (ISO, VHD/VHDX); 7-Zip opens the rest", "double-click to mount (ISO, DMG); 7-Zip/The Unarchiver for the rest", "Disks (built in) or 7-Zip"),
 "dmg": ("7-Zip can look inside, but the apps in it are for Mac", "double-click to mount", "7-Zip can look inside"),
}
def app_key(kind, cat):
    if kind in APPS: return kind
    if kind in ("cr2", "cr3", "nef", "arw", "dng", "orf", "rw2", "raf", "exr"): return "raw"
    if kind == "avif": return "heic" if OS == "Windows" else "image"
    if kind in ("doc", "xls", "ppt", "ole", "docx", "xlsx", "pptx", "odt", "ods", "odp", "odg", "rtf", "wps"): return "office"
    if kind in ("pages", "numbers", "key"): return "apple"
    if kind in ("html", "svg"): return "web"
    if kind in ("xml", "json", "txt"): return "text"
    if kind in ("deb", "rpm"): return "package"
    if kind == "dmg": return "dmg"
    return {"ebook": "ebook", "program": "exe"}.get(cat, cat)

def head_tail(path, n=4096):
    with open(path, "rb") as f:
        h = f.read(n)
        try: f.seek(-512, 2); t = f.read(512)
        except OSError: t = h[-512:]
    return h, t

def from_zip(path):
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist(); s = set(names)
            mt = ""
            if "mimetype" in s:
                with z.open("mimetype") as f: mt = f.read(200).decode("ascii", "ignore").strip()   # never more: it can be a trap
    except Exception:   # damaged zip (no index): read the file names in the local headers instead
        try: raw = open(path, "rb").read(1 << 20)
        except OSError: return "zip"
        for mark, k in ((b"application/epub+zip", "epub"), (b"opendocument.text", "odt"), (b"opendocument.spreadsheet", "ods"),
                        (b"opendocument.presentation", "odp"), (b"word/", "docx"), (b"xl/", "xlsx"), (b"ppt/", "pptx"),
                        (b"AndroidManifest.xml", "apk"), (b"3D/3dmodel", "3mf"), (b"META-INF/MANIFEST.MF", "jar")):
            if mark in raw: return k
        return "zip"
    if mt == "application/epub+zip": return "epub"
    for k in ("odt", "ods", "odp", "odg"):
        if mt.startswith("application/vnd.oasis.opendocument." + {"odt": "text", "ods": "spreadsheet", "odp": "presentation", "odg": "graphics"}[k]): return k
    if any(n.startswith("word/") for n in names): return "docx"
    if any(n.startswith("xl/") for n in names): return "xlsx"
    if any(n.startswith("ppt/") for n in names): return "pptx"
    if "AndroidManifest.xml" in s: return "apk"
    if "META-INF/MANIFEST.MF" in s: return "jar"
    if "3D/3dmodel.model" in s or any(n.lower().endswith(".model") and n.startswith("3D/") for n in names): return "3mf"
    if "Index/Document.iwa" in s or any(n.startswith("Index/") for n in names):
        for k in ("pages", "numbers", "key"):
            if any(k in n.lower() for n in names): return k
        return "pages"
    return "zip"

def ole_kind(path):
    try:
        with open(path, "rb") as f: b = f.read(2 * 1024 * 1024)
    except OSError: return "ole"
    u = lambda s: s.encode("utf-16-le")
    if u("WordDocument") in b: return "doc"
    if u("Workbook") in b or u("Book") in b: return "xls"
    if u("PowerPoint Document") in b: return "ppt"
    if u("__substg1.0_") in b: return "msg"
    if b"MatOST" in b or u("Contents") in b and b"WPS" in b: return "wps"
    if b"\x84\xe6\x2c\x00" in b or u("\u4840\u3e3f") in b or b"Windows Installer" in b: return "msi"
    return "ole"

def is_text(h):
    if not h or b"\x00" in h[:2048]: return False
    try: h[:2048].decode("utf-8")
    except UnicodeDecodeError as e:
        if e.start < 2040: return False
    return True

def identify(path):
    """Return a kind key from K, or 'empty', 'zeros', 'unknown'."""
    size = os.path.getsize(path)
    if size == 0: return "empty"
    h, t = head_tail(path)
    if h.strip(b"\x00") == b"" and t.strip(b"\x00") == b"": return "zeros"
    s = lambda sig, off=0: h[off:off + len(sig)] == sig
    if s(b"\xff\xd8\xff"): return "jpg"
    if s(b"\x89PNG\r\n\x1a\n"): return "png"
    if s(b"GIF87a") or s(b"GIF89a"): return "gif"
    if s(b"BM") and len(h) > 14 and struct.unpack("<I", h[2:6])[0] in (size, 0): return "bmp"
    if s(b"II*\x00") or s(b"MM\x00*"):
        if h[8:10] == b"CR": return "cr2"
        low = h.lower()
        for mark, k in ((b"nikon", "nef"), (b"sony", "arw"), (b"olympus", "orf")):
            if mark in low: return k
        return "dng" if b"\xc6\x12" in h or b"\x12\xc6" in h else "tif"
    if s(b"IIRO") or s(b"IIRS") or s(b"MMOR"): return "orf"
    if s(b"IIU\x00"): return "rw2"
    if s(b"FUJIFILMCCD-RAW"): return "raf"
    if s(b"8BPS"): return "psd"
    if s(b"gimp xcf"): return "xcf"
    if s(b"v/1\x01"): return "exr"
    if s(b"\x00\x00\x01\x00") and len(h) > 6 and 0 < h[4] < 64: return "ico"
    if s(b"\xff\x0a") or s(b"\x00\x00\x00\x0cJXL "): return "jxl"
    if s(b"ftyp", 4):
        brand = h[8:12].decode("latin-1").strip().lower(); compat = h[8:64].decode("latin-1").lower()
        if brand in ("heic", "heix", "heim", "heis", "hevc", "hevx", "mif1", "msf1"):
            return "avif" if "avif" in compat and "heic" not in compat else "heic"
        if brand in ("avif", "avis"): return "avif"
        if brand == "crx": return "cr3"
        if brand == "qt": return "mov"
        if brand.startswith("3g"): return "3gp"
        if brand in ("m4a", "m4b", "m4p"): return "m4a"
        return "mp4"
    if s(b"RIFF"):
        sub = h[8:12]
        return {b"WAVE": "wav", b"AVI ": "avi", b"WEBP": "webp", b"CDDA": "wav"}.get(sub, "unknown")
    if s(b"\x1a\x45\xdf\xa3"): return "webm" if b"webm" in h[:64] else "mkv"
    if s(b"FLV\x01"): return "flv"
    if s(b"\x30\x26\xb2\x75\x8e\x66\xcf\x11"): return "wmv"
    if s(b"\x00\x00\x01\xba") or s(b"\x00\x00\x01\xb3"): return "mpg"
    if s(b"G") and len(h) > 376 and h[188] == 0x47 and h[376] == 0x47: return "ts"
    if len(h) > 384 and h[4] == 0x47 and h[196] == 0x47: return "ts"
    if s(b"ID3") or (len(h) > 1 and h[0] == 0xff and h[1] & 0xe0 == 0xe0 and h[1] & 0x06): return "mp3"
    if s(b"fLaC"): return "flac"
    if s(b"OggS"): return "ogg"
    if s(b"FORM") and h[8:12] in (b"AIFF", b"AIFC"): return "aiff"
    if s(b"FORM") and h[8:12] in (b"DJVU", b"DJVM"): return "djvu"
    if s(b"AT&TFORM"): return "djvu"
    if s(b"#!AMR"): return "amr"
    if s(b"MThd"): return "mid"
    if s(b"caff"): return "caf"
    if len(h) > 1 and h[0] == 0xff and h[1] & 0xf6 == 0xf0: return "m4a"   # raw AAC (ADTS)
    if s(b"%PDF"): return "pdf"
    if b"%PDF-" in h[:1024]: return "pdf"
    if s(b"{\\rtf"): return "rtf"
    if s(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"): return ole_kind(path)
    if s(b"PK\x03\x04") or s(b"PK\x05\x06"): return from_zip(path)
    if s(b"SQLite format 3\x00"): return "sqlite"
    if s(b"Standard Jet DB", 4) or s(b"Standard ACE DB", 4): return "mdb"
    if h[60:68] in (b"BOOKMOBI", b"TEXtREAd"): return "mobi"
    if s(b"ITSF"): return "chm"
    if s(b"Rar!\x1a\x07"): return "rar"
    if s(b"7z\xbc\xaf\x27\x1c"): return "7z"
    if s(b"\x1f\x8b"): return "gz"
    if s(b"BZh"): return "bz2"
    if s(b"\xfd7zXZ\x00"): return "xz"
    if s(b"\x28\xb5\x2f\xfd"): return "zst"
    if s(b"MSCF"): return "cab"
    if s(b"ustar", 257): return "tar"
    if s(b"AC10") and h[4:6].isdigit(): return "dwg"
    if s(b"\x00\x01\x00\x00\x00") or s(b"true"): return "ttf"
    if s(b"OTTO"): return "otf"
    if s(b"wOFF"): return "woff"
    if s(b"wOF2"): return "woff2"
    if s(b"ttcf"): return "ttc"
    if s(b"glTF"): return "glb"
    if s(b"BLENDER"): return "blend"
    if s(b"MZ"): return "exe"
    if s(b"\x7fELF"): return "elf"
    if h[:4] in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xfe\xed\xfa\xcf"):
        return "jar" if h[:4] == b"\xca\xfe\xba\xbe" and struct.unpack(">I", h[4:8])[0] > 40 else "macho"
    if s(b"!<arch>\ndebian"): return "deb"
    if s(b"\xed\xab\xee\xdb"): return "rpm"
    if s(b"vhdxfile"): return "vhdx"
    if s(b"KDMV") or s(b"# Disk DescriptorFile"): return "vmdk"
    if s(b"QFI\xfb"): return "qcow2"
    if s(b"MSWIM\x00\x00\x00"): return "wim"
    if t[-512:-504] == b"conectix" or s(b"conectix"): return "vhd"
    if t[:4] == b"koly": return "dmg"
    if size > 0x8006:
        try:
            with open(path, "rb") as f: f.seek(0x8001); iso = f.read(5)
            if iso == b"CD001": return "iso"
        except OSError: pass
    if size >= 512 and len(h) >= 512 and h[510:512] == b"\x55\xaa" and not is_text(h): return "img"
    if size >= 1024 and h[512:520] == b"EFI PART": return "img"
    # binary STL: 80-byte header, triangle count, 50 bytes per triangle
    if size >= 134 and size == 84 + 50 * struct.unpack("<I", h[80:84])[0]: return "stl"
    if is_text(h):
        txt = h.decode("utf-8", "ignore").lstrip("\ufeff \r\n\t"); low = txt[:600].lower()
        if low.startswith("solid") and "facet" in low: return "stl"
        if low.startswith("iso-10303-21"): return "step"
        if re.match(r"0\s*\r?\n\s*section", low): return "dxf"
        if re.search(r"^(;.*\n)*\s*(g[0-9]{1,2}|m[0-9]{2,3})\b", low, re.M) and re.search(r"^g[01] ", low, re.M): return "gcode"
        if re.search(r"^v -?\d", low, re.M) and re.search(r"^(f|vn|vt|o|mtllib) ", low, re.M): return "obj"
        if low.startswith("<!doctype html") or low.startswith("<html") or "<html" in low[:300]: return "html"
        if "<svg" in low: return "svg"
        if low.startswith("<?xml"): return "xml"
        if low[:1] in "{[" and txt.rstrip()[-1:] in "}]" and size < 50 << 20:
            try: json.loads(open(path, encoding="utf-8").read()); return "json"
            except Exception: pass
        if re.match(r"(received|return-path|from|delivered-to|message-id|mime-version):", low) and "\nsubject:" in low: return "eml"
        return "txt"
    return "unknown"

# ---- step 4: converters -------------------------------------------------------------------------------------
def conversions(kind):
    """List of (target ext, why, function(src, dst) -> bool) available on this computer."""
    out = []; soffice = which("soffice", "libreoffice"); ff = which("ffmpeg")
    lo = lambda fmt: (lambda a, b: lo_convert(soffice, a, b, fmt))
    if kind in ("heic", "avif") or kind in ("cr2", "cr3", "nef", "arw", "dng", "orf", "rw2", "raf", "tif", "psd", "bmp", "webp"):
        if OS == "Darwin": out.append(("jpg", "JPEG opens everywhere", lambda a, b: run(["sips", "-s", "format", "jpeg", a, "--out", b])))
        elif which("heif-convert") and kind == "heic": out.append(("jpg", "JPEG opens everywhere", lambda a, b: run(["heif-convert", a, b])))
        elif ff and kind == "heic": out.append(("jpg", "JPEG opens everywhere", lambda a, b: run([ff, "-nostdin", "-y", "-i", a, b]) and whole_picture(a, b)))
        elif ff and kind in ("avif", "webp", "bmp", "tif"): out.append(("jpg", "JPEG opens everywhere", lambda a, b: run([ff, "-nostdin", "-y", "-i", a, b])))
        elif OS == "Windows" and kind in ("heic", "webp", "bmp", "tif"): out.append(("jpg", "JPEG opens everywhere", ps_image))
    if kind in ("doc", "rtf", "html", "wps", "ole"):
        if soffice: out.append(("docx", "Word format opens in every office app", lo("docx")))
        elif OS == "Darwin" and kind != "wps": out.append(("docx", "Word format opens in every office app", lambda a, b: run(["textutil", "-convert", "docx", a, "-output", b])))
        elif OS == "Windows" and kind in ("doc", "rtf"): out.append(("docx", "Word format opens in every office app", ps_word))
    if kind in ("xls",) and soffice: out.append(("xlsx", "modern Excel format", lo("xlsx")))
    if kind in ("ppt",) and soffice: out.append(("pptx", "modern PowerPoint format", lo("pptx")))
    if kind in ("odt", "ods", "odp", "pages", "numbers", "key") and soffice:
        tgt = {"odt": "docx", "ods": "xlsx", "odp": "pptx", "pages": "docx", "numbers": "xlsx", "key": "pptx"}[kind]
        out.append((tgt, "Microsoft Office format", lo(tgt)))
    if kind in ("wmv", "amr", "caf", "aiff", "flac", "ogg"):
        if kind in ("amr", "caf", "aiff", "flac") and OS == "Darwin":
            out.append(("m4a", "AAC audio plays on every phone and computer", lambda a, b: run(["afconvert", "-f", "m4af", "-d", "aac", a, b])))
        elif ff and kind != "mid": out.append(("mp3", "MP3 plays everywhere", lambda a, b: run([ff, "-nostdin", "-y", "-i", a, "-vn", "-q:a", "2", b])))
    if kind in ("avi", "flv", "wmv", "mpg", "ts", "3gp", "mkv", "webm") and ff:
        out.append(("mp4", "MP4 plays on every phone, TV and computer", lambda a, b: run([ff, "-nostdin", "-y", "-i", a, "-c:v", "libx264", "-c:a", "aac", "-movflags", "+faststart", b], 3600)))
    if kind == "mov" and ff:
        out.append(("mp4", "MP4 plays on Windows and Android too", lambda a, b: run([ff, "-nostdin", "-y", "-i", a, "-c", "copy", "-movflags", "+faststart", b], 1800)))
    return out

def whole_picture(heic, jpg):
    """iPhone photos are stored in tiles and older ffmpeg versions save just one of them: compare the sizes."""
    with open(heic, "rb") as f: h = f.read(1 << 20)
    want = max([struct.unpack(">II", h[m.end() + 4:m.end() + 12]) for m in re.finditer(b"ispe", h) if m.end() + 12 <= len(h)] or [(0, 0)], key=lambda s: s[0] * s[1])
    with open(jpg, "rb") as f: j = f.read(1 << 20)
    i = 2
    while i + 9 < len(j) and j[i] == 0xFF:
        if 0xC0 <= j[i + 1] <= 0xCF and j[i + 1] not in (0xC4, 0xC8, 0xCC):
            y, x = struct.unpack(">HH", j[i + 5:i + 9]); return x * y >= 0.9 * want[0] * want[1]
        i += 2 + struct.unpack(">H", j[i + 2:i + 4])[0]
    return False

def lo_convert(soffice, a, b, fmt):
    tmp = b + ".lo-tmp"
    os.makedirs(tmp, exist_ok=True)
    ok = run([soffice, "--headless", "--norestore", "--convert-to", fmt, "--outdir", tmp, a], 600)
    made = [os.path.join(tmp, n) for n in os.listdir(tmp)]
    if ok and made: shutil.move(made[0], b)
    shutil.rmtree(tmp, ignore_errors=True)
    return os.path.isfile(b)

def _ps(script, a, b):
    return run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script, a, b], 300)
def ps_image(a, b):   # Windows Imaging Component (built in; HEIC needs the free Store extension)
    return _ps("& { param($a,$b) Add-Type -AssemblyName PresentationCore; $s=[IO.File]::OpenRead($a); "
               "$d=[Windows.Media.Imaging.BitmapDecoder]::Create($s,'None','OnLoad'); $e=New-Object Windows.Media.Imaging.JpegBitmapEncoder; "
               "$e.Frames.Add($d.Frames[0]); $o=[IO.File]::Create($b); $e.Save($o); $o.Close(); $s.Close() }", a, b)
def ps_word(a, b):    # only if Word is installed
    return _ps("& { param($a,$b) $w=New-Object -ComObject Word.Application; $w.Visible=$false; "
               "$d=$w.Documents.Open($a,$false,$true); $d.SaveAs2($b,16); $d.Close(); $w.Quit() }", a, b)

# ---- copies, undo -------------------------------------------------------------------------------------------
def free_name(folder, stem, ext):
    n = os.path.join(folder, stem + ("." + ext if ext else ""))
    i = 2
    while os.path.exists(n):
        n = os.path.join(folder, "%s %d%s" % (stem, i, "." + ext if ext else "")); i += 1
    return n

def made_before(src, what):
    """The copy an earlier run made of this file, if it is still there and the file hasn't changed since."""
    try:
        with open(UNDO, encoding="utf-8") as f: lines = f.read().splitlines()
    except OSError: return None
    for line in lines:
        try: r = json.loads(line)
        except ValueError: continue
        try:
            if r.get("from") == src and r.get("what") == what and os.path.isfile(r["made"]) and os.path.getmtime(src) <= r["time"]: return r["made"]
        except (OSError, KeyError, TypeError): continue
    return None

def drop_own(p):
    """Take away our own half-made copy after a failure (never a user file: free_name picked a new name)."""
    try:
        if os.path.isfile(p): os.remove(p)
    except OSError: pass

def remember(src, made, what):
    os.makedirs(REPORTS, exist_ok=True)
    with open(UNDO, "a", encoding="utf-8") as f:
        f.write(json.dumps({"time": time.time(), "from": src, "made": made, "what": what}) + "\n")

def undo():
    if not os.path.isfile(UNDO): say("Nothing to undo: no copies have been made."); return 0
    q = os.path.join(STICK, "Quarantine", "fileopen-" + time.strftime("%Y%m%d-%H%M%S")); n = 0
    lines = open(UNDO, encoding="utf-8").read().splitlines()
    for line in lines:
        try: r = json.loads(line)
        except ValueError: continue
        p = r.get("made")
        if p and os.path.isfile(p):
            os.makedirs(q, exist_ok=True)
            dest = free_name(q, os.path.splitext(os.path.basename(p))[0], os.path.splitext(p)[1][1:])
            shutil.move(p, dest); n += 1
            with open(os.path.join(q, "where-they-were.txt"), "a", encoding="utf-8") as f: f.write("%s <- %s\n" % (os.path.basename(dest), p))
    os.replace(UNDO, UNDO + ".done-" + time.strftime("%Y%m%d-%H%M%S"))
    say("Moved %d copies Unbrick made to %s (nothing deleted; the originals were never touched)." % (n, q) if n else "The copies were already gone. Nothing to undo.")
    return 0

# ---- the doctor ---------------------------------------------------------------------------------------------
def broken_check(path):
    """Ask the broken-file repairer. Returns (status, message)."""
    if not os.path.isfile(FIXFILE): return None, ""
    args = [sys.executable, FIXFILE] + (["--json", path] if MODE == "auto" else ["--check", "--json", path])
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=900, errors="replace")
        for line in r.stdout.splitlines():
            if line.startswith("{"):
                d = json.loads(line); return d.get("status"), d.get("message", "")
    except Exception as e: log("fixfile error on %s: %s" % (path, e))
    return None, ""

REPAIRABLE = {"docx", "xlsx", "pptx", "odt", "ods", "odp", "epub", "zip", "7z", "rar", "pdf", "jpg", "png", "mp4", "mov", "m4a", "mp3", "wav", "sqlite", "3gp"}
SAFE_TEXT_EXTS = set(K["txt"][1]) | {"xml", "html", "htm", "json", "svg", "gcode", "obj", "dxf", "stl", "step", "stp", "eml", "rtf"}

BINARY_EXTS = {e for k, v in K.items() if v[2] not in ("text", "program") and k not in ("xml", "json", "html", "svg", "gcode", "obj", "dxf", "step", "eml", "stl") for e in v[1]}
EXTRA_OK = {"docx": ("docm", "dotx", "dotm"), "xlsx": ("xlsm", "xltx", "xltm", "xlsb"), "pptx": ("pptm", "potx", "ppsx"),
            "doc": ("dot",), "xls": ("xlt",), "ppt": ("pps", "pot"), "odt": ("ott",), "ods": ("ots",), "zip": ("xps", "oxps", "sketch", "kra", "ora", "cbz"),
            "pdf": ("ai",), "tif": ("tif", "tiff"), "rar": ("cbr",), "7z": ("cb7",), "ttf": ("ttf", "dfont"), "jpg": ("thm",)}

# many programs keep their own files inside one of these (a Scratch .sb3 is a ZIP): an ending Unbrick doesn't know isn't wrong
WRAPPERS = ("zip", "ole", "gz", "bz2", "xz", "sqlite", "jar", "apk", "tif", "mp4", "mkv", "tar", "cab", "img", "exe")
KNOWN_EXTS = {e for v in K.values() for e in v[1]} | {"bak", "tmp", "dat", "file", "bin", "old"}
ALSO = {"audio": ("m4r", "m4p", "aax", "mp2", "mpga", "mka", "spx", "ogx", "wave", "bwf", "aifc"), "video": ("ogv", "divx", "m2t", "f4v", "lrv", "insv")}

def cloud_only(path):
    """True for a OneDrive / iCloud file whose contents are only online: reading it would download it."""
    try: st = os.lstat(path)
    except OSError: return False
    return bool(getattr(st, "st_file_attributes", 0) & 0x441000 or (OS == "Darwin" and getattr(st, "st_flags", 0) & 0x40000000))

def doctor(path, stats):
    name = os.path.basename(path); stem, dot, ext = name.rpartition(".")
    if not dot or not stem: stem, ext = name, ""
    ext = ext.lower()
    say(""); say("%s" % path)
    if name.startswith("~$"):
        say("  1 identify  a small note Office leaves while a document is open, not a document. Nothing to do."); return
    if cloud_only(path):
        say("  1 identify  this file is only in the cloud. Open it once so it downloads, then check it again."); stats["unreadable"] += 1; return
    try: kind = identify(path)
    except OSError as e:
        say("  1 identify  could not read it (%s). If it lives on a failing disk, copy it off with Disk health > Grab." % (e.strerror or e)); stats["unreadable"] += 1; return
    if kind in ("empty", "zeros"):
        say("  1 identify  the file is %s: the data is no longer in it." % ("0 bytes" if kind == "empty" else "all zeros"))
        say("  5 damage    nothing inside can be repaired. Deep Recovery may find an earlier copy (backups, cloud, previews).")
        stats["damaged"] += 1; return
    if kind == "unknown":
        say("  1 identify  the contents don't match any of the ~100 kinds Unbrick knows.")
        st, msg = broken_check(path) if ext in {e for k in REPAIRABLE for e in K[k][1]} else (None, "")
        if st and st not in ("fine", "skipped"): say("  5 damage    " + msg); stats["damaged"] += 1
        else: say("  hint        it may be encrypted, a program's private format, or badly damaged. Try the app that made it.")
        stats["unknown"] += 1; return
    desc, exts, cat = K[kind]
    say("  1 identify  what it really is: %s (read from the contents, not the name)." % desc)
    # step 2: name
    textish = kind in ("txt", "xml", "json", "html", "svg", "gcode", "obj", "dxf", "step", "eml") and ext not in BINARY_EXTS
    program = kind in ("elf", "macho", "exe") and ext not in BINARY_EXTS
    right = ext in exts or textish or program or ext in EXTRA_OK.get(kind, ()) or (kind == "txt" and ext in SAFE_TEXT_EXTS) or (kind in ("elf", "macho") and ext == "") \
        or (kind == "zip" and ext in ("cbz", "kmz", "xpi", "whl", "nupkg", "vsix", "ipa", "aab", "xapk")) \
        or (kind == "xml" and ext in SAFE_TEXT_EXTS) or (kind == "ole" and ext in ("doc", "xls", "ppt", "msg", "pub", "vsd", "msi")) \
        or (kind in ("exe",) and ext in ("sys", "scr", "cpl", "ocx", "efi", "com")) or (kind == "mp4" and ext in ("mov", "m4a", "m4v", "3gp")) \
        or (kind == "mov" and ext in ("mp4", "m4v")) or (kind == "gz" and ext in ("tgz",)) or (kind == "img" and ext in ("bin", "raw", "dd", "iso")) \
        or ext in ALSO.get(cat, ()) or (kind in WRAPPERS and ext and ext not in KNOWN_EXTS) or re.fullmatch(r"\d{3}", ext) \
        or (kind == "wmv" and ext in ("wma", "asf")) or (kind == "tif" and ext in ("dng", "nef", "arw", "cr2"))
    if right:
        say("  2 name      the name ends in .%s, which matches." % ext if ext else "  2 name      this kind of file needs no ending.")
    else:
        new = exts[0]
        say("  2 name      %s, but it is really .%s: that is why it won't open (or opens in the wrong app)." %
            ("the name has no extension" if not ext else "the name says .%s" % ext, new))
        stats["wrongname"] += 1
        if kind in ("exe", "elf", "macho", "msi", "jar", "apk") and ext in ("pdf", "jpg", "doc", "docx", "txt", "png", "mp3", "mp4", "zip", "xlsx"):
            say("  warning     a program dressed up as a %s is a classic trick. Don't run it unless you are sure where it came from." % ext.upper())
        elif new and MODE == "auto":
            old = made_before(path, "renamed copy")
            dst = free_name(os.path.dirname(path), name if not ext else stem, new)
            if old: say("              already saved by an earlier run: %s" % os.path.basename(old))
            else:
              try:
                shutil.copy2(path, dst); remember(path, dst, "renamed copy")
                say("              FIXED saved a copy with the right name: %s (the original is untouched)" % os.path.basename(dst)); stats["copies"] += 1
              except OSError as e: drop_own(dst); say("              could not save a copy next to it (%s)." % (e.strerror or e))
        elif new: say("              Fix saves a copy named \"%s.%s\" next to it." % (name if not ext else stem, new))
    # step 3: app
    a = APPS.get(app_key(kind, cat))
    if a:
        here = {"Windows": 0, "Darwin": 1}.get(OS, 2)
        say("  3 app       opens with: %s (this computer). Windows: %s. Mac: %s. Linux: %s." % (a[here], a[0], a[1], a[2]))
    # step 4: convert
    conv = conversions(kind)
    if conv:
        tgt, why, fn = conv[0]
        old = made_before(path, "converted")
        if old: say("  4 convert   already converted by an earlier run: %s" % os.path.basename(old))
        elif MODE == "auto":
            dst = free_name(os.path.dirname(path), (stem if ext else name) + " (converted)", tgt)
            ok = False
            try: ok = fn(path, dst) and os.path.isfile(dst) and os.path.getsize(dst) > 0
            except KeyboardInterrupt: drop_own(dst); raise
            except Exception as e: log("convert %s: %s" % (path, traceback.format_exc()))
            if ok:
                try: remember(path, dst, "converted")
                except OSError: ok = False; log("could not write the undo list on the stick, so no copy was kept")
            if ok: say("  4 convert   FIXED made a .%s copy (%s): %s" % (tgt, why, os.path.basename(dst))); stats["converted"] += 1
            else:
                drop_own(dst)
                say("  4 convert   tried to make a .%s copy but the converter couldn't read it (details in Reports/fileopen.log)." % tgt)
        else: say("  4 convert   Fix can also make a .%s copy (%s) with a tool already on this computer." % (tgt, why))
    elif kind in ("doc", "xls", "ppt", "wps", "pages", "numbers", "key", "heic", "wmv", "amr", "avi", "flv", "mkv"):
        say("  4 convert   no converter on this computer for this one; installing LibreOffice or ffmpeg (both free, official sites) would let Fix convert it.")
    # step 5: damage
    if kind in REPAIRABLE:
        st, msg = broken_check(path)
        if st and st not in ("fine", "damaged", "repaired", "partial", "failed", "empty"): say("  5 damage    " + msg)
        elif st and st != "fine":
            say("  5 damage    " + msg + ("" if st not in ("repaired", "partial") else " (repaired copy saved; undo with: Repair broken files > Undo)")); stats["damaged"] += 1
        elif st == "fine": say("  5 damage    the inside checks out: no damage found.")

def walk(paths):
    for p in paths:
        p = os.path.abspath(os.path.expanduser(p))
        if os.path.isfile(p): yield p
        elif os.path.isdir(p):
            for root, dirs, files in os.walk(p):
                dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("node_modules", "Library", "AppData")]
                for f in sorted(files):
                    if f.startswith(".") or " (repaired)" in f or " (converted)" in f: continue
                    try:
                        if stat.S_ISREG(os.stat(os.path.join(root, f)).st_mode): yield os.path.join(root, f)   # not a pipe: it would wait for ever
                    except OSError: continue
        else: say("Not found: %s" % p)

def main(argv):
    if argv[:1] == ["undo"]: return undo()
    paths = argv or [os.path.join(os.path.expanduser("~"), "Downloads")]
    say("Files that won't open  (%s: %s)" % (MODE, "explain only, nothing is written" if MODE != "auto" else "copies with the right name/format are saved next to the originals; originals untouched"))
    say("How it works: the first bytes of a file say what it really is; Unbrick compares that with the name, names a free app, converts awkward formats and sends damaged files to the repairer.")
    stats = dict.fromkeys(("files", "wrongname", "copies", "converted", "damaged", "unknown", "unreadable"), 0)
    global HOLD
    folder = any(os.path.isdir(os.path.expanduser(p)) for p in paths); shown = {True: 0, False: 0}
    for f in walk(paths):
        stats["files"] += 1; before = dict(stats)
        if stats["files"] > MAX_FILES: say("\nStopped after %d files; pick a smaller folder for the rest." % MAX_FILES); break
        if folder: HOLD = []
        try: doctor(f, stats)
        except Exception:
            log("error on %s:\n%s" % (f, traceback.format_exc())); say("  could not check this file (details in Reports/fileopen.log)."); stats["unreadable"] += 1
        finally: lines, HOLD = HOLD or [], None
        wrong = stats != before; shown[wrong] += 1
        if shown[wrong] <= (50 if wrong else 10): [say(x) for x in lines]       # the rest is counted below
        if stats["files"] % 200 == 0: say("  ... %d files checked" % stats["files"])
    if folder and shown[False] > 10: say("\n... and %d more files with nothing wrong." % (shown[False] - 10))
    if folder and shown[True] > 50: say("... and %d more files with something to look at: check a smaller folder to see them." % (shown[True] - 50))
    say("")
    say("Summary: %(files)d files, %(wrongname)d with the wrong name, %(damaged)d damaged, %(unknown)d unknown kind." % stats)
    if MODE == "auto": say("Made %(copies)d renamed copies and %(converted)d converted copies. Undo: fileopen.py undo (moves them to the stick's Quarantine folder)." % stats)
    elif stats["wrongname"] or stats["damaged"]: say("Press Fix to save correctly named / converted / repaired copies. Originals are never changed.")
    say("FILEOPEN-SUMMARY " + " ".join("%s=%d" % kv for kv in stats.items()))
    return 0

def _stop(signum, frame): raise KeyboardInterrupt      # "stop" in the app: half-made copies are taken away first

if __name__ == "__main__":
    import signal
    signal.signal(signal.SIGTERM, _stop)
    try: sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt: say("Stopped."); sys.exit(1)
    except Exception:
        log(traceback.format_exc()); say("Something went wrong; the details are in Reports/fileopen.log. Nothing was changed."); sys.exit(1)
